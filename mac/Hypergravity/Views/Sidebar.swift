import SwiftUI

/// The name, the black hole with the memory around it, and all sessions in the order they
/// need you.
struct Sidebar: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Spacer()
                SidebarButton(isOpen: true) { window.showsSidebar = false }
            }
            .padding(.trailing, 12)
            .frame(height: 52)
            .background { WindowDragArea() }

            HStack {
                Text("Hypergravity").type(.brand).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                NewButton { window.startNew() }
            }
            .padding(.horizontal, 20)

            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    mac.padding(.horizontal, 20).padding(.top, 14)
                    lists.padding(.top, 22)
                }
                .padding(.bottom, 16)
            }
            .scrollBounceBehavior(.basedOnSize)

            foot
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Sessions")
    }

    // MARK: - This Mac

    private var mac: some View {
        Button { window.showMac() } label: {
            VStack(alignment: .leading, spacing: 12) {
                HoleOfThisMac(size: 128)
                    .frame(maxWidth: .infinity)
                MacLines()
            }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityHint("Shows models and memory")
        .help("Models and memory")
    }

    // MARK: - Sessions

    @ViewBuilder
    private var lists: some View {
        let groups = app.groups
        VStack(alignment: .leading, spacing: 18) {
            group("Waiting for you", groups.waiting)
            group("Working", groups.working)
            group("Earlier", groups.earlier)
            if app.hasSessions, groups.all.isEmpty {
                Text("Your sessions will be listed here.")
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.horizontal, 20)
            }
        }
    }

    @ViewBuilder
    private func group(_ title: String, _ sessions: [SessionSummary]) -> some View {
        if !sessions.isEmpty {
            LazyVStack(alignment: .leading, spacing: 0) {
                MacLabel(title).padding(.horizontal, 20).padding(.bottom, 4)
                ForEach(sessions) { session in
                    SessionRow(session: session, isOpen: window.sessionID == session.id) { window.show(session.id) }
                        .padding(.horizontal, 10)
                }
            }
        }
    }

    private var foot: some View {
        HStack {
            Button("Search") { window.isSearching = true }
                .help("Search and go to a session (\(AppCommand.search.keys))")
            Spacer(minLength: 8)
            PhoneButton()
        }
        .buttonStyle(.macQuiet())
        .padding(.horizontal, 20)
        .frame(height: 44)
        .overlay(alignment: .top) { Rule() }
    }
}

/// The round button with a plus, at the size of the Mac.
private struct NewButton: View {
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Path { path in
                path.move(to: CGPoint(x: 5.5, y: 0))
                path.addLine(to: CGPoint(x: 5.5, y: 11))
                path.move(to: CGPoint(x: 0, y: 5.5))
                path.addLine(to: CGPoint(x: 11, y: 5.5))
            }
            .stroke(HG.ink, lineWidth: 1.5)
            .frame(width: 11, height: 11)
            .frame(width: 32, height: 32)
            .overlay { Circle().strokeBorder(HG.dim, lineWidth: 1) }
            .contentShape(Circle())
        }
        .buttonStyle(.row)
        .accessibilityLabel("New session")
        .help("New session (\(AppCommand.newSession.keys))")
    }
}

/// Says whether a phone is there, and leads to the pairing window.
private struct PhoneButton: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Button(app.phones.contains(where: \.connected) ? "Phone connected" : "Pair a phone") {
            Desk.shared.openPairing()
        }
    }
}

/// The black hole with the ring of this Mac's memory, or what stands in for it.
struct HoleOfThisMac: View {
    @Environment(AppModel.self) private var app
    @Environment(\.holesRest) private var rests

    let size: CGFloat
    var touch: BlackHoleTouch = .none

    var body: some View {
        if app.isConnected || app.status != nil {
            if let loading = app.loading {
                LoadingHole(progress: loading.progress, size: size, touch: touch, isCovered: rests)
            } else {
                MemoryHole(share: app.memory, state: state, size: size, lineWidth: size > 200 ? 5 : 3, touch: touch, isCovered: rests)
            }
        } else {
            QuietHole(size: size)
        }
    }

    private var state: BlackHoleState {
        if !app.groups.working.isEmpty { return .running }
        return app.groups.waiting.isEmpty ? .idle : .waiting
    }
}

/// The model and the memory in two lines.
struct MacLines: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let words = MacSentence(app)
        VStack(alignment: .leading, spacing: 2) {
            Text(words.title).type(.macBar).foregroundStyle(HG.ink).lineLimit(1)
            Text(words.note).type(.macNote).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What this Mac is ready for, in plain words.
@MainActor
struct MacSentence {
    let title: String
    let note: String

    init(_ app: AppModel) {
        let free = app.memory.map { "\(MemoryWords.number($0.free)) of \(MemoryWords.gigabytes($0.total)) free." }
        if let loading = app.loading {
            title = app.modelName(loading.modelID)
            note = "Loading, \(Int((loading.progress * 100).rounded())) percent."
            return
        }
        if let notice = HelperNotice(app.supervisor.state) {
            title = "Not running"
            note = notice.title + "."
            return
        }
        switch app.modelServer {
        case .unknown:
            title = app.isConnected ? "Looking for models" : "Starting"
            note = ""
        case .notInstalled:
            title = "LM Studio is missing"
            note = "It runs the models on this Mac."
        case .closed:
            title = "LM Studio is closed"
            note = "It runs the models on this Mac."
        case let .farAway(host):
            title = "No models"
            note = "LM Studio on \(host) does not answer."
        case .noModels:
            title = "No models yet"
            note = free ?? ""
        case .noneLoaded:
            title = "No model loaded"
            note = free ?? "One is loaded when you send a message."
        case .ready:
            title = app.loadedModel?.displayName ?? app.status?.loadedModels.first.map(app.modelName) ?? "Ready"
            // In a line this short only the fact. The page says how much and why.
            let loaded = app.memory?.isModelMostlyOnDisk == true ? "Loaded, mostly on the disk now." : "Loaded."
            note = [loaded, free].compactMap { $0 }.joined(separator: " ")
        }
    }
}

// MARK: - One session

struct SessionRow: View {
    @Environment(AppModel.self) private var app

    let session: SessionSummary
    let isOpen: Bool
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        Button(action: onOpen) {
            HStack(spacing: 11) {
                StatusMark(kind: session.mark, size: 15)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 8) {
                        Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        SessionTime(session: session)
                    }
                    // How it stands is never cut short.
                    Text(SessionWords.line(session, approval: app.approval(for: session.id), question: app.question(for: session.id)))
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .lineLimit(3)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .frame(minHeight: 48)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .contextMenu { SessionMenu(session: session) }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
    }
}

/// A running clock while it works, the time of the last change otherwise.
struct SessionTime: View {
    @Environment(\.scenePhase) private var phase
    let session: SessionSummary

    var body: some View {
        Group {
            if session.isWaiting {
                EmptyView()
            } else if session.isActive, let start = session.startedAt {
                TimelineView(.animation(minimumInterval: 1, paused: phase != .active)) { context in
                    Text(DurationFormatter.clock(since: start, now: context.date))
                }
            } else {
                Text(Self.short(session.updatedAt))
            }
        }
        .type(.macMono)
        .foregroundStyle(HG.dim)
        .fixedSize()
    }

    /// "14:20", or "2:20p" where the clock has twelve hours. The list is narrow.
    private static func short(_ raw: String) -> String {
        guard let date = TimestampFormatter.parse(raw), Calendar.current.isDateInToday(date) else { return TimestampFormatter.short(raw) }
        return date.formatted(.dateTime.hour(.defaultDigits(amPM: .narrow)).minute()).filter { !$0.isWhitespace }
    }
}

/// What can be done with a session, for the right mouse button.
struct SessionMenu: View {
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        Button("Open in Its Own Window") { Desk.shared.openAlone(session.id) }
        Divider()
        Button("Show Folder in Finder") { Outside.showInFinder(session.workspacePath) }
        Button("Open Terminal in Folder") { Outside.openTerminal(in: session.workspacePath) }
        Divider()
        Button("Rename…") { window.ask = .rename(session.id) }
        Button("Delete…") { window.ask = .delete(session.id) }
    }
}
