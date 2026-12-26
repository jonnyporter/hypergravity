import SwiftUI

/// The name, this Mac with its black hole, and all sessions by how they stand.
struct Sidebar: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    /// Of what is done, only the newest few are shown at first.
    @State private var showsAllDone = false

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
            HStack(spacing: 13) {
                HoleOfThisMac(size: 62)
                MacLines()
            }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityHint("Shows models and memory")
        .help("Models and memory")
    }

    // MARK: - Sessions

    private var lists: some View {
        VStack(alignment: .leading, spacing: 18) {
            ForEach(app.groups.groups) { group in
                LazyVStack(alignment: .leading, spacing: 0) {
                    MacLabel(group.title).padding(.horizontal, 20).padding(.bottom, 4)
                    ForEach(shown(group)) { session in
                        SessionRow(session: session, isOpen: window.sessionID == session.id, lines: group.state == .done ? 1 : 3) {
                            window.show(session.id)
                        }
                        .padding(.horizontal, 10)
                    }
                    if group.hidesSome {
                        Button(showsAllDone ? Copy.List.fewer : Copy.List.all(group.sessions.count)) { showsAllDone.toggle() }
                            .buttonStyle(.macQuiet())
                            .padding(.leading, 46)
                    }
                }
            }
            if app.hasSessions, app.groups.groups.isEmpty {
                Text("Your sessions will be listed here.")
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.horizontal, 20)
            }
        }
    }

    /// The one that is open always has its place, however old it is.
    private func shown(_ group: SessionGroups.Group) -> [SessionSummary] {
        showsAllDone ? group.sessions : group.few(with: window.sessionID)
    }

    private var foot: some View {
        HStack {
            Button("Search") { window.isSearching = true }
                .help("Search and open a session (\(AppCommand.search.keys))")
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
        Button(app.phones.contains(where: \.connected) ? "Phone connected" : app.phones.isEmpty ? "Pair a phone" : "Phone paired") {
            Desk.shared.openPairing()
        }
    }
}

/// The black hole with the ring of this Mac's memory, or what stands in for it.
struct HoleOfThisMac: View {
    @Environment(AppModel.self) private var app

    let size: CGFloat
    var touch: BlackHoleTouch = .none

    var body: some View {
        if app.isConnected || app.status != nil {
            if let loading = app.loading {
                LoadingHole(progress: loading.progress, size: size, touch: touch)
            } else {
                MemoryHole(share: app.memory, state: state, size: size, lineWidth: size > 200 ? 5 : 3, touch: touch)
            }
        } else {
            QuietHole(size: size)
        }
    }

    private var state: BlackHoleState {
        if !app.groups[.working].isEmpty { return .running }
        return app.groups.waiting.isEmpty ? .idle : .waiting
    }
}

/// This Mac, its model and its memory in a few short lines.
struct MacLines: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let words = MacSentence(app)
        VStack(alignment: .leading, spacing: 2) {
            Text(Copy.List.thisMac).type(.macBar).foregroundStyle(HG.ink).lineLimit(1)
            Group {
                Text(words.title).lineLimit(2)
                if !words.short.isEmpty { Text(words.short) }
            }
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What this Mac is ready for, in plain words.
@MainActor
struct MacSentence {
    let title: String
    let note: String
    /// The same without what the title says already, where there is little room.
    let short: String

    init(_ app: AppModel) {
        let words = Self.read(app)
        (title, note) = (words.title, words.note)
        short = words.short ?? words.note
    }

    private static func read(_ app: AppModel) -> (title: String, note: String, short: String?) {
        let free = app.memory.map { "\(MemoryWords.number($0.free)) of \(MemoryWords.gigabytes($0.total)) memory free." }
        if let loading = app.loading {
            return (app.modelName(loading.modelID), "Loading, \(Int((loading.progress * 100).rounded()))%", nil)
        }
        if let notice = HelperNotice(app.supervisor.state) { return ("Not running", notice.title + ".", nil) }
        switch app.modelServer {
        case .unknown: return (app.isConnected ? "Checking for models" : "Starting", "", nil)
        case .notInstalled: return ("LM Studio not installed", "Needed for models on this Mac.", nil)
        case .closed: return ("LM Studio isn’t open", "Open it to run models on this Mac.", nil)
        case let .farAway(host): return ("No models", "LM Studio on \(host) isn’t responding.", nil)
        case .noModels:
            if let placeLine = app.modelPlaces.first(where: { $0.state != .there })?.problemLine {
                return (placeLine, free ?? "", nil)
            }
            return ("No models", free ?? "", nil)
        case .noneLoaded: return ("No model loaded", free ?? "A model loads when you send a message.", nil)
        case .ready:
            let name = app.loadedModel?.displayName ?? app.status?.loadedModels.first.map(app.modelName) ?? "Ready"
            // In a line this short only the fact. The page says how much and why.
            let isOnDisk = app.memory?.isModelMostlyOnDisk == true
            let loaded = isOnDisk ? "Loaded, mostly moved to disk." : "Loaded."
            let note = [loaded, free].compactMap { $0 }.joined(separator: " ")
            return (name, note, isOnDisk ? note : free ?? loaded)
        }
    }
}

// MARK: - One session

struct SessionRow: View {
    @Environment(AppModel.self) private var app

    let session: SessionSummary
    let isOpen: Bool
    /// The reason is whole as long as someone may have to do something.
    var lines = 1
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        let line = SessionLine(session, approval: app.approval(for: session.id), question: app.question(for: session.id))
        // The quietest gray is hard to read on the ground of the open one.
        let quiet = isOpen ? HG.muted : HG.dim
        Button(action: onOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 11) {
                StatusMark(kind: session.mark, size: 13)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                VStack(alignment: .leading, spacing: 1) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        SessionTime(session: session, color: quiet)
                    }
                    SessionReason(line: line, code: .macMonoSmall, lines: lines, folder: quiet)
                        .type(.macNote)
                        .multilineTextAlignment(.leading)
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
        .help(line.plain)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(session.title), \(session.mark.spoken)")
        .accessibilityValue(line.plain)
        .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
    }
}

/// A running clock while something is under way, the time of the last change otherwise.
struct SessionTime: View {
    let session: SessionSummary
    var color = HG.dim

    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if let start = session.runsSince {
                TimelineView(TickingSchedule(start: start, isPaused: scenePhase == .background)) { context in
                    Text(DurationFormatter.clock(since: start, now: context.date))
                }
            } else {
                Text(Self.short(session.updatedAt))
            }
        }
        .type(.macMono)
        .foregroundStyle(color)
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
        Button("Open in separate window") { Desk.shared.openAlone(session.id) }
        Divider()
        Button("Show folder in Finder") { Outside.showInFinder(session.workspacePath) }
        Button("Open Terminal in folder") { Outside.openTerminal(in: session.workspacePath) }
        Divider()
        Button("Rename…") { window.ask = .rename(session.id) }
        Button("Delete…") { window.ask = .delete(session.id) }
    }
}
