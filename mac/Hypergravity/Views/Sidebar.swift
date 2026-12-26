import SwiftUI

/// The name, this Mac with its black hole, and all sessions by how they stand.
struct Sidebar: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    /// Of what is done, only the newest few are shown at first.
    @State private var showsAllDone = false
    @State private var showsAllProjects = false

    static let fewProjects = 4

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
                    if app.supportsProjects, !app.projects.isEmpty {
                        projects.padding(.top, 20)
                    }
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

    // MARK: - Projects

    private var projects: some View {
        let shown = visibleProjects
        return VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Project.name).padding(.horizontal, 20).padding(.bottom, 4)
            ForEach(shown) { project in
                SidebarProjectRow(
                    project: project,
                    isOpen: window.projectPath == WindowModel.normalizedProjectPath(project.path)
                ) {
                    window.showProject(project.path)
                }
                .padding(.horizontal, 10)
            }
            if showsAllProjects ? app.projects.count > Self.fewProjects : shown.count < app.projects.count {
                Button(showsAllProjects ? Copy.List.fewer : Copy.List.all(app.projects.count)) {
                    showsAllProjects.toggle()
                }
                .buttonStyle(.macQuiet())
                .padding(.leading, 20)
            }
        }
    }

    private var visibleProjects: [ProjectRow] {
        guard !showsAllProjects, app.projects.count > Self.fewProjects else { return app.projects }
        let top = Array(app.projects.prefix(Self.fewProjects))
        guard let openPath = window.projectPath,
              !top.contains(where: { WindowModel.normalizedProjectPath($0.path) == openPath }),
              let open = app.projects.first(where: { WindowModel.normalizedProjectPath($0.path) == openPath }) else {
            return top
        }
        return top + [open]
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
        let words = MacSentence.sidebar(app)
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

/// A quiet project entry reused by the sidebar and search panel.
struct SidebarProjectRow: View {
    let project: ProjectRow
    let isOpen: Bool
    var showsPath = false
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        Button(action: onOpen) {
            HStack(alignment: .center, spacing: 8) {
                if isOpen && !showsPath {
                    Chevron(direction: .forward, width: 4.5, lineWidth: 1.4)
                        .foregroundStyle(HG.muted)
                        .frame(width: 6)
                }
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: project.name)
                        .type(isOpen && !showsPath ? .macRowStrong : .macRow)
                        .foregroundStyle(isOpen || isOver || showsPath ? HG.ink : HG.muted)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    if showsPath {
                        Text(verbatim: PathWords.short(project.path))
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, showsPath ? 6 : 4)
            .frame(minHeight: showsPath ? 48 : 30)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .help(PathWords.short(project.path))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(project.name)
        .accessibilityValue(PathWords.short(project.path))
        .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
    }
}

/// What can be done with a session, for the right mouse button.
struct SessionMenu: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        Button("Open in separate window") { Desk.shared.openAlone(session.id) }
        if app.supportsProjects {
            Button(Copy.Project.openProject) {
                let path = session.effectiveProjectPath
                if window.isSingle { Desk.shared.showProject(path) } else { window.showProject(path) }
            }
        }
        Divider()
        Button("Show folder in Finder") { Outside.showInFinder(session.workspacePath) }
        Button("Open Terminal in folder") { Outside.openTerminal(in: session.workspacePath) }
        Divider()
        Button("Rename…") { window.ask = .rename(session.id) }
        Button("Delete…") { window.ask = .delete(session.id) }
    }
}
