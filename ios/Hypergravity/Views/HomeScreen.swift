import SwiftUI

/// The first screen of a paired phone: the Mac, what waits for you, what runs, what is done.
struct HomeScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    private var isOnTop: Bool { navigator.path.isEmpty }

    var body: some View {
        VStack(spacing: 0) {
            head
            if let issue = appState.connectionIssue, !appState.isConnected {
                OfflineHome(issue: issue)
            } else if appState.sessions.isEmpty {
                EmptyHome(isLoading: appState.serverStatus == nil)
            } else {
                BusyHome(isCovered: !isOnTop)
            }
        }
        .screen()
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            if appState.serverStatus == nil { await appState.refreshAll() } else { await appState.refreshLiveSilently() }
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
    }

    private var head: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Text("Hypergravity")
                    .type(.brand)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                if appState.isConnected || appState.connectionIssue == nil {
                    if appState.sessions.isEmpty {
                        Button(MacWords.kind(appState.connectionConfig?.macName ?? "")) { navigator.open(.mac) }
                            .buttonStyle(.quiet())
                    } else {
                        PlusButton(label: "New session") { navigator.open(.newSession(NewSessionDraft())) }
                    }
                }
            }
            .frame(minHeight: 44)
            if let banner = appState.deepLinkBanner {
                NoticeLine(text: banner) { appState.deepLinkBanner = nil }
            }
            if let error = appState.lastError {
                NoticeLine(text: error, isProblem: true) { appState.lastError = nil }
            } else if let news = appState.news {
                NoticeLine(text: news) { appState.news = nil }
            }
        }
        .padding(.horizontal, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .padding(.top, 3)
    }
}

/// Something that happened, in one line, until it is closed.
struct NoticeLine: View {
    let text: String
    var isProblem = false
    let onClose: () -> Void

    var body: some View {
        if !text.isEmpty {
            HStack(alignment: .center, spacing: 12) {
                Text(text)
                    .type(.small)
                    .foregroundStyle(isProblem ? HG.bad : HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                Button(action: onClose) {
                    CrossMark()
                        .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                        .frame(width: 11, height: 11)
                        .frame(width: 44, height: 32, alignment: .trailing)
                        .contentShape(Rectangle().inset(by: -6))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Put away")
            }
            .accessibilityElement(children: .contain)
        }
    }
}

struct CrossMark: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: rect.origin)
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY))
        path.move(to: CGPoint(x: rect.maxX, y: rect.minY))
        path.addLine(to: CGPoint(x: rect.minX, y: rect.maxY))
        return path
    }
}

// MARK: - With sessions

private struct BusyHome: View {
    let isCovered: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @State private var problems: [String: String] = [:]
    @State private var toDelete: SessionSummary?
    /// Of what is done, only the newest few are shown at first.
    @State private var showsAllDone = false

    var body: some View {
        let groups = SessionGroups(appState.sessions).groups
        List {
            Group {
                MacHero(isCovered: isCovered)
                    .padding(.top, 8)
                    .padding(.bottom, 4)

                ForEach(groups) { group in
                    SectionLabel(group.title)
                        .padding(.top, group.id == groups.first?.id ? 14 : 22)
                        .padding(.bottom, 8)
                    ForEach(Array((showsAllDone ? group.sessions : group.few()).enumerated()), id: \.element.id) { place, session in
                        row(session, place: place, isFirst: group.id == groups.first?.id && place == 0)
                            .deletable { toDelete = session }
                    }
                    if group.hidesSome {
                        Button(showsAllDone ? Copy.List.fewer : Copy.List.all(group.sessions.count)) { showsAllDone.toggle() }
                            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                            .padding(.leading, SessionRow.indent)
                    }
                }
            }
            .frame(maxWidth: ScreenWidth.column - 2 * Space.side)
            .frame(maxWidth: .infinity, alignment: .leading)
            .listRowInsets(EdgeInsets(top: 0, leading: Space.side, bottom: 0, trailing: Space.side))
            .listRowSeparator(.hidden)
            .listRowBackground(Color.clear)
        }
        .listStyle(.plain)
        .environment(\.defaultMinListRowHeight, 0)
        .scrollContentBackground(.hidden)
        .contentMargins(.bottom, 24, for: .scrollContent)
        .pullForNews { await appState.refreshAll() }
        .confirmationDialog(
            "Delete \(toDelete?.title ?? "this session")?",
            isPresented: Binding(get: { toDelete != nil }, set: { if !$0 { toDelete = nil } }),
            titleVisibility: .visible,
            presenting: toDelete
        ) { session in
            Button("Delete", role: .destructive) {
                Task { await appState.deleteSession(id: session.id) }
            }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("The conversation is removed from your Mac. Files it changed stay as they are.")
        }
    }

    private func row(_ session: SessionSummary, place: Int, isFirst: Bool) -> some View {
        let need = session.isWaiting ? appState.needs[session.id] : nil
        return SessionRow(
            session: session, need: need, place: place, isFirst: isFirst,
            isSending: need?.approval.map { appState.submittingApprovalIDs.contains($0.id) } ?? false,
            problem: problems[session.id],
            onOpen: { open(session, need) },
            onDecide: { approval, decision in
                Task { problems[session.id] = await appState.decide(approval, decision) }
            }
        )
    }

    /// What waits for an answer opens at once, everything else opens its conversation.
    private func open(_ session: SessionSummary, _ need: SessionNeed?) {
        if case let .approval(approval) = need {
            return navigator.open(.approval(sessionID: session.id, approval: approval))
        }
        guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
        if case let .question(question) = need {
            navigator.path += [.chat(chat), .chatQuestion(chat, questionID: question.id)]
        } else {
            navigator.open(.chat(chat))
        }
    }
}

private extension View {
    func deletable(_ delete: @escaping () -> Void) -> some View {
        swipeActions(edge: .trailing, allowsFullSwipe: false) {
            // Not a destructive role: the row would leave before the question is answered.
            Button("Delete", action: delete).tint(HG.bad)
        }
        .contextMenu { Button("Delete", role: .destructive, action: delete) }
    }
}

extension SessionSummary {
    /// How it ended. `nil` while it works or waits, and before the first message.
    var ending: RunEnding? {
        if case let .ended(ending) = RunState(session: self) { return ending }
        return nil
    }

    /// Where it worked and how it ended.
    var doneNote: String { "\(workspaceName), \(ending?.short ?? "not started yet")" }

    var pastNote: String {
        if isWaiting { return "Was waiting for you" }
        guard isActive else { return doneNote }
        switch activeState {
        case .loadingModel: return "Was loading its model"
        case .thinking: return "Was thinking"
        case .streaming: return "Was writing"
        default: return "Was at work in \(workspaceName)"
        }
    }
}

/// One session: how it stands, its name and why it stands there. What it asks can be answered
/// right here where all of it fits.
private struct SessionRow: View {
    let session: SessionSummary
    var need: SessionNeed?
    /// Changes when the row moves, so that a tap on its way is not taken.
    var place = 0
    /// The first one that needs someone has the one filled button of the screen.
    var isFirst = false
    var isSending = false
    var problem: String?
    let onOpen: () -> Void
    let onDecide: (ApprovalRequest, ApprovalDecision) -> Void

    @State private var armed: String?

    /// Where the words begin behind the mark.
    static let indent: CGFloat = 28

    private var key: String { "\(need?.id ?? "") \(place)" }

    var body: some View {
        let line = SessionLine(session, approval: need?.approval, question: need?.question)
        let short = need?.approval.flatMap { ApprovalText($0).canApproveFromCard($0) ? $0 : nil }
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    StatusMark(kind: session.mark, size: 14)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(session.title)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            time
                        }
                        SessionReason(line: line, code: .monoSmall, lines: short == nil ? 3 : nil)
                            .type(.label)
                        // Whatever can be allowed here is shown whole.
                        if let command = short.flatMap({ ApprovalText($0).command(besides: line.reason) }) {
                            Text(verbatim: command)
                                .type(.monoSmall)
                                .foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .multilineTextAlignment(.leading)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 58)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("\(session.title), \(session.mark.spoken)")
            .accessibilityValue(line.plain)
            .accessibilityAddTraits(.isButton)
            if need != nil {
                HStack(spacing: 18) { answers(short) }
                    .disabled(isSending)
                    .padding(.leading, Self.indent)
                    .padding(.top, 2)
                    .padding(.bottom, 12)
            }
            if let problem { ProblemText(problem).padding(.leading, Self.indent).padding(.bottom, 12) }
        }
        .overlay(alignment: .top) { Rule() }
        .task(id: key) {
            armed = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armed = key }
        }
    }

    /// - Parameter short: an approval of which nothing is left unseen here.
    @ViewBuilder
    private func answers(_ short: ApprovalRequest?) -> some View {
        if let short {
            // Only what was said about this very approval counts.
            let known = session.work.flatMap { $0.asks == nil || $0.asks?.id == short.id ? $0 : nil }
            Button(known?.offers(.allow)?.title ?? Copy.Row.allow) { if armed == key { onDecide(short, .approve) } }
                .mainButton(isFilled: isFirst, size: .small)
            Button(known?.offers(.refuse)?.title ?? Copy.Row.refuse) { if armed == key { onDecide(short, .reject) } }
                .plainButton(isStrong: true)
        } else {
            Button(need?.question == nil ? Copy.Row.look : session.work?.offers(.answer)?.title ?? Copy.Row.answer, action: onOpen)
                .mainButton(isFilled: isFirst, size: .small)
        }
    }

    /// Nothing runs while it waits for an answer.
    @ViewBuilder
    private var time: some View {
        if session.isWaiting {
            EmptyView()
        } else if session.isActive, let start = session.activeStartedAt.flatMap(TimestampFormatter.parse) {
            RunningClock(since: start)
        } else {
            Text(TimestampFormatter.short(session.updatedAt))
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
        }
    }
}

/// The Mac at a glance: its memory as a ring, its model and what is free in words.
private struct MacHero: View {
    let isCovered: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let words = MacSentence(appState)
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12))
            : AnyLayout(HStackLayout(spacing: 16))
        layout {
            MemoryHole(
                share: MemoryShare(status: appState.serverStatus, models: appState.models),
                state: state,
                size: 88,
                touch: .turn,
                isCovered: isCovered,
                onTap: { navigator.open(.mac) }
            )
            Button { navigator.open(.mac) } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(Copy.List.yourMac(MacWords.kind(appState.connectionConfig?.macName ?? "")))
                        .type(.name)
                        .foregroundStyle(HG.ink)
                    Group {
                        Text(words.model)
                        if !words.memory.isEmpty { Text(words.memory) }
                    }
                    .type(.label)
                    .foregroundStyle(HG.muted)
                }
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .frame(minHeight: 44)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
            .accessibilityHint("Opens your Mac and its models")
        }
    }

    /// The fastest thing that happens on the Mac sets the pace.
    private var state: BlackHoleState {
        let states = appState.sessions.filter(\.isActive).map(\.activeState)
        for state in [AgentState.streaming, .runningTool, .thinking, .loadingModel, .waitingApproval, .waitingAnswer]
        where states.contains(state) {
            return BlackHoleState(state)
        }
        return .idle
    }
}

/// What the Mac is ready for: the model in one line, its memory in the other.
struct MacSentence {
    let model: String
    let memory: String

    @MainActor
    init(_ appState: AppState) {
        guard let status = appState.serverStatus else {
            (model, memory) = ("Looking for it.", "")
            return
        }
        let free = status.hasMemoryTelemetry
            ? "\(MemoryWords.number(status.memoryAvailableGB)) of \(MemoryWords.gigabytes(status.memoryTotalGB)) memory free."
            : ""
        if let load = appState.load, load.phase == .running {
            model = "Loading \(appState.displayName(for: load.modelID))"
            memory = "This can take a minute."
        } else if !status.lmStudioOnline {
            model = "LM Studio is not open"
            memory = Copy.List.opensLMStudio
        } else if let name = appState.loadedModelDisplayName {
            model = name
            let share = MemoryShare(status: status, models: appState.models)
            // In a line this short only the fact. The page says how much and why.
            memory = share?.isModelMostlyOnDisk == true ? "Loaded, mostly on the disk now." : free.isEmpty ? "Loaded." : free
        } else {
            model = "No model loaded"
            memory = free.isEmpty ? Copy.List.loadsOne : free
        }
    }
}

// MARK: - Without sessions

private struct EmptyHome: View {
    let isLoading: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        ScreenPage {
            MemoryHole(
                share: MemoryShare(status: appState.serverStatus, models: appState.models),
                size: 290,
                lineWidth: 4,
                gap: 3,
                touch: .turnAndRipple,
                isCovered: !navigator.path.isEmpty
            )
            .padding(.top, 38)
            VStack(spacing: 10) {
                Text(title)
                    .type(.title)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Text(note)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
            .padding(.top, 34)
        } bottom: {
            Button("Start a session") { navigator.open(.newSession(NewSessionDraft())) }
                .buttonStyle(.pill())
                .disabled(isLoading)
        }
    }

    private var title: String {
        guard let status = appState.serverStatus else { return "Looking for your Mac" }
        return status.lmStudioOnline ? "Your Mac is ready" : "LM Studio is not open"
    }

    private var note: String {
        guard let status = appState.serverStatus else { return "This takes a moment." }
        guard status.lmStudioOnline else { return "Open it on your Mac. Your models live there." }
        guard let name = appState.loadedModelDisplayName else {
            return "Pick a folder and say what you need. The model loads when you start."
        }
        return "\(name) is loaded. Pick a folder and say what you need."
    }
}

// MARK: - Out of reach

/// Nothing here is live, and nothing looks as if it were.
private struct OfflineHome: View {
    let issue: ConnectionIssue

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let heard = appState.lastHeardAt.map { TimestampFormatter.short($0) }
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
                    : AnyLayout(HStackLayout(spacing: 18))
                layout {
                    QuietHole()
                    VStack(alignment: .leading, spacing: 5) {
                        Text(issue.title)
                            .type(.heading)
                            .foregroundStyle(HG.ink)
                            .accessibilityAddTraits(.isHeader)
                        Text([heard.map { "Last heard from at \($0)." }, issue.message].compactMap { $0 }.joined(separator: " "))
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                ButtonPair {
                    if issue.isFixedByPairing {
                        Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }
                            .buttonStyle(.pill(height: 48))
                    } else {
                        Button(appState.isRefreshing ? "Trying" : "Try again") {
                            Task { await appState.refreshAll() }
                        }
                        .buttonStyle(.pill(height: 48))
                        .disabled(appState.isRefreshing)
                    }
                    Button("Connection") { navigator.open(.connection) }
                        .buttonStyle(.pill(.outlined, height: 48))
                }
                .padding(.top, 22)

                if appState.sessions.contains(where: \.isActive) {
                    NoteBox(text: "Work that was running keeps going on the Mac. You will see it here once it answers.")
                        .padding(.top, 20)
                }
                if !appState.sessions.isEmpty {
                    SectionLabel(heard.map { "As it was at \($0)" } ?? "As it was")
                        .padding(.top, 28)
                        .padding(.bottom, 8)
                    ForEach(appState.sessions.sorted { $0.updatedAt > $1.updatedAt }) { session in
                        PastRow(session: session)
                    }
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 18)
            .padding(.bottom, 24)
            .frame(maxWidth: ScreenWidth.column)
            .frame(maxWidth: .infinity)
        }
        .pullForNews { await appState.refreshAll() }
    }
}

private struct PastRow: View {
    let session: SessionSummary

    var body: some View {
        HStack(spacing: 14) {
            StatusMark(kind: .done)
            RowText(title: session.title, note: session.pastNote, titleColor: HG.muted, noteColor: HG.dim)
            Text(TimestampFormatter.short(session.updatedAt))
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
        }
        .padding(.vertical, 8)
        .frame(minHeight: 62)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}
