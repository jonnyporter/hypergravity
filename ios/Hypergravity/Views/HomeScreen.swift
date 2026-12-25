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

    private struct Groups {
        var waiting: [SessionSummary] = []
        var working: [SessionSummary] = []
        var earlier: [SessionSummary] = []

        init(_ sessions: [SessionSummary]) {
            for session in sessions {
                if session.isWaiting { waiting.append(session) }
                else if session.isActive { working.append(session) }
                else { earlier.append(session) }
            }
            // The one that has waited longest comes first, and stays there.
            waiting.sort { $0.updatedAt < $1.updatedAt }
            working.sort { ($0.activeStartedAt ?? "") > ($1.activeStartedAt ?? "") }
            earlier.sort { $0.updatedAt > $1.updatedAt }
        }
    }

    var body: some View {
        let groups = Groups(appState.sessions)
        List {
            Group {
                MacHero(isCovered: isCovered)
                    .padding(.top, 10)

                if !groups.waiting.isEmpty {
                    SectionLabel("Waiting for you").padding(.top, 14).padding(.bottom, 10)
                    ForEach(Array(groups.waiting.enumerated()), id: \.element.id) { index, session in
                        waitingCard(session, place: index)
                            .padding(.bottom, index + 1 < groups.waiting.count ? 10 : 0)
                            .deletable { toDelete = session }
                    }
                }
                if !groups.working.isEmpty {
                    SectionLabel("Working")
                        .padding(.top, groups.waiting.isEmpty ? 14 : 26)
                        .padding(.bottom, 10)
                    ForEach(groups.working) { session in
                        SessionRow(session: session, kind: .working) { open(session) }
                            .deletable { toDelete = session }
                    }
                }
                if !groups.earlier.isEmpty {
                    SectionLabel("Earlier").padding(.top, 14).padding(.bottom, 10)
                    ForEach(groups.earlier) { session in
                        SessionRow(session: session, kind: .done) { open(session) }
                            .deletable { toDelete = session }
                    }
                }
            }
            .frame(maxWidth: ScreenWidth.column - 2 * Space.side)
            .frame(maxWidth: .infinity)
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

    @ViewBuilder
    private func waitingCard(_ session: SessionSummary, place: Int) -> some View {
        let need = appState.needs[session.id]
        VStack(alignment: .leading, spacing: 8) {
            WaitingCard(
                title: session.title,
                need: cardNeed(need),
                isSending: need?.approval.map { appState.submittingApprovalIDs.contains($0.id) } ?? false,
                place: place,
                onLook: { look(at: session, need) },
                onApprove: { approval in
                    Task { problems[session.id] = await appState.decide(approval, .approve) }
                }
            )
            if let problem = problems[session.id] { ProblemText(problem) }
        }
    }

    private func cardNeed(_ need: SessionNeed?) -> WaitingCard.Need {
        switch need {
        case let .approval(approval): return .approval(approval)
        case let .question(question): return .question(question)
        case nil: return .unknown
        }
    }

    private func look(at session: SessionSummary, _ need: SessionNeed?) {
        switch need {
        case let .approval(approval):
            navigator.open(.approval(sessionID: session.id, approval: approval))
        case let .question(question):
            guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
            navigator.path += [.chat(chat), .chatQuestion(chat, questionID: question.id)]
        case nil:
            open(session)
        }
    }

    private func open(_ session: SessionSummary) {
        guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
        navigator.open(.chat(chat))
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
    var isWaiting: Bool {
        hasPendingApproval || hasPendingQuestion || activeState == .waitingApproval || activeState == .waitingAnswer
    }

    /// What it does now, from its plan where it has one.
    var workNote: String {
        if let step = planSteps.first(where: { $0.status == .inProgress }) { return step.title }
        let focus = currentFocus?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !focus.isEmpty { return focus }
        switch activeState {
        case .loadingModel: return "Loading the model"
        case .thinking: return "Thinking"
        case .streaming: return "Writing"
        case .runningTool: return "At work in \(workspaceName)"
        case .idle, .waitingApproval, .waitingAnswer: return workspaceName
        }
    }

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

private struct SessionRow: View {
    let session: SessionSummary
    let kind: StatusMark.Kind
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 14) {
                StatusMark(kind: kind == .done && session.ending?.offersToGoOn == true ? .unfinished : kind)
                RowText(title: session.title, note: kind == .working ? session.workNote : session.doneNote, isStrong: true)
                if kind == .working, let start = session.activeStartedAt.flatMap(TimestampFormatter.parse) {
                    RunningClock(since: start)
                } else {
                    Text(TimestampFormatter.short(session.updatedAt))
                        .type(.monoSmall)
                        .foregroundStyle(HG.dim)
                }
            }
            .padding(.vertical, 8)
            .frame(minHeight: 66)
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}

/// The Mac at a glance: the loaded model in words, its memory as a ring.
private struct MacHero: View {
    let isCovered: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let words = MacSentence(appState)
        let hole = MemoryHole(
            share: MemoryShare(status: appState.serverStatus, models: appState.models),
            state: state,
            size: 136,
            touch: .turn,
            isCovered: isCovered,
            onTap: { navigator.open(.mac) }
        )
        let text = Button { navigator.open(.mac) } label: {
            VStack(alignment: .leading, spacing: 4) {
                Text(words.title).type(.name).foregroundStyle(HG.ink)
                Text(words.note).type(.small).foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            .frame(minHeight: 44)
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("Opens your Mac and its models")

        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 12) { hole; text }
        } else {
            HStack(spacing: 10) {
                text
                hole.padding(.trailing, -6)
            }
            .frame(minHeight: 148)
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

/// The Mac's state in a title and a sentence.
struct MacSentence {
    let title: String
    let note: String

    @MainActor
    init(_ appState: AppState) {
        let mac = MacWords.kind(appState.connectionConfig?.macName ?? "")
        guard let status = appState.serverStatus else {
            title = "Your \(mac)"
            note = "Looking for it."
            return
        }
        let free = status.hasMemoryTelemetry
            ? "\(MemoryWords.number(status.memoryAvailableGB)) of \(MemoryWords.gigabytes(status.memoryTotalGB)) memory free."
            : ""
        if let load = appState.load, load.phase == .running {
            title = "Loading \(appState.displayName(for: load.modelID))"
            note = "On your \(mac). This can take a minute."
        } else if !status.lmStudioOnline {
            title = "LM Studio is not open"
            note = "Open it on your \(mac) to use its models."
        } else if let name = appState.loadedModelDisplayName {
            title = name
            let share = MemoryShare(status: status, models: appState.models)
            note = share?.isModelMostlyOnDisk == true
                ? "Loaded on your \(mac), but mostly moved to the disk while nobody used it. The first answer takes longer."
                : "Loaded on your \(mac). \(free)".trimmingCharacters(in: .whitespaces)
        } else {
            title = "No model loaded"
            note = "Your \(mac) loads one when you start. \(free)".trimmingCharacters(in: .whitespaces)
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
