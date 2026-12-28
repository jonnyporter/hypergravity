import SwiftUI

/// The window: sessions at the left, the conversation in the middle, one panel at the right
/// when it is asked for. A window for one session is the same without the list.
struct MainWindow: View {
    @Environment(AppModel.self) private var app
    @State private var window: WindowModel
    @AppStorage("SidePanelWidth") private var sideWidth = 440.0

    init(window: WindowModel) {
        _window = State(initialValue: window)
    }

    var body: some View {
        GeometryReader { proxy in
            let _ = app.connectionGeneration
            let activeSessionSide: (SessionSummary, Conversation)? = window.hasSide
                ? window.sessionID.flatMap { id in
                    guard let session = app.session(id), let conversation = app.conversation(id) else { return nil }
                    return (session, conversation)
                }
                : nil
            let activeProjectSide: (ProjectWork, WindowModel.ProjectSide)? = window.hasSide
                ? window.projectPath.flatMap { path in
                    guard let side = window.projectSide, let work = app.projectWork(for: path) else { return nil }
                    return (work, side)
                }
                : nil
            let space = WindowSpace(
                width: proxy.size.width,
                showsSidebar: window.showsSidebar && !window.isSingle,
                hasSide: activeSessionSide != nil || activeProjectSide != nil,
                wanted: max(sideWidth, window.wantedWidth ?? 0)
            )
            HStack(spacing: 0) {
                if space.sidebar > 0 {
                    Sidebar().frame(width: space.sidebar - 1)
                    HG.rule.frame(width: 1).accessibilityHidden(true)
                }
                if !space.sideCovers {
                    middle.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                if let (session, conversation) = activeSessionSide {
                    SidePanel(conversation: conversation, socket: conversation.socket, steps: conversation.steps, session: session, covers: space.sideCovers, width: space.side, widest: space.widestSide) { choose($0) }
                        .frame(width: space.side)
                        .overlay(alignment: .leading) {
                            if !space.sideCovers { SideHandle(width: Binding(get: { sideWidth }, set: choose), current: space.side, maximum: space.widestSide) }
                        }
                } else if let (work, side) = activeProjectSide {
                    ProjectSidePanel(work: work, side: side, covers: space.sideCovers)
                        .id(ObjectIdentifier(work))
                        .frame(width: space.side)
                        .overlay(alignment: .leading) {
                            if !space.sideCovers { SideHandle(width: Binding(get: { sideWidth }, set: choose), current: space.side, maximum: space.widestSide) }
                        }
                }
            }
            .frame(width: proxy.size.width, height: proxy.size.height)
            .environment(\.listPlace, ListPlace(isShown: space.sidebar > 0, isGivenUp: space.givesUpList))
        }
        .safeAreaInset(edge: .top, spacing: 0) { DiskSpaceBanner(client: app.client) }
        .ignoresSafeArea()
        .frame(minWidth: window.isSingle ? 480 : 720, minHeight: app.activeApps.isEmpty ? 480 : 400)
        .overlay {
            if window.isSearching { SearchPanel() }
            if let finding = window.finding, let id = window.sessionID, let files = app.files {
                FinderPanel(kind: finding, place: .session(id), service: files.service).id(finding)
            }
        }
        .sheet(item: $window.ask) { AskView(ask: $0) }
        .background {
            Color.clear
                .sheet(isPresented: $window.isImporting) {
                    ImportView()
                        .environment(app)
                        .environment(window)
                }
        }
        .modifier(QueuedStartWatch())
        .onDrop(of: [.fileURL], isTargeted: nil) { drop($0) }
        .onExitCommand {
            guard !window.isSearching, !window.isImporting, window.finding == nil, window.ask == nil else { return }
            closePanel(of: window, app)
        }
        .overlay(alignment: .bottom) {
            if let notice = window.nightNotice {
                Button(notice) { window.nightNotice = nil }.buttonStyle(.macPill(isFilled: false))
                    .padding().background(HG.background)
            }
        }
        .background { if !window.isSingle { RulesWatcher() } }
        .onChange(of: app.isConnected, initial: true) { _, connected in
            guard connected, !window.isSingle, !app.preferences.offeredPermissions else { return }
            window.offersPermissions = true
        }
        .sheet(isPresented: Binding(get: { window.offersPermissions }, set: { shown in
            if !shown { app.preferences.offeredPermissions = true }
            window.offersPermissions = shown
        })) {
            MacPermissionSheet(guide: app.permissions) { window.offersPermissions = false }
        }
        .windowLife()
        .macLook()
        .opensFiles(window.door)
        .background {
            WindowResponderObserver(model: window)
                .frame(width: 0, height: 0)
                .accessibilityHidden(true)
        }
        .environment(window)

        .environment(KeymapStore.shared)
        // A session that was deleted, here or on the phone. Cached archived sessions stay open across refreshes.
        .onChange(of: window.isSearching) { _, searching in
            if searching { window.focusedArea = nil }
        }
        .onChange(of: app.openableSessionIDs) { _, ids in
            if let id = window.sessionID, app.hasSessions, !ids.contains(id), !window.isStarting { window.startNew() }
        }
    }

    /// What somebody chooses holds from then on, also for files with longer lines.
    private func choose(_ width: Double) {
        sideWidth = width
        window.chooseWidth()
    }

    @ViewBuilder
    private var middle: some View {
        switch window.place {
        case .start:
            StartView()
        case let .session(id):
            if let session = app.session(id), let conversation = app.conversation(id) {
                ConversationView(conversation: conversation, socket: conversation.socket, session: session)
                    .id(id)
            } else if app.hasSessions {
                PlainPage(title: Copy.Screen.labelSessionDeleted, text: Copy.Screen.labelNothingToShow)
            } else {
                VStack(spacing: 0) {
                    TopBar {
                        Text(verbatim: app.launchList?.rows.first { $0.id == id }?.title ?? Copy.Screen.labelSession)
                            .type(.macBar).foregroundStyle(HG.ink).lineLimit(1)
                        Spacer()
                    }
                    if let notice = HelperNotice(app.supervisor.state) {
                        NoticeView(notice: notice).padding(24)
                        Spacer()
                    } else {
                        OpeningSession(step: .current(app))
                    }
                }
            }
        case let .project(path):
            ProjectView(path: path)
                .id(path)
        case .rules:
            if let client = app.client, let list = app.rulesList {
                RulesView(client: client, list: list)
                    .id(app.connectionGeneration)
                    .disabled(!app.isConnected)
                    .opacity(app.isConnected ? 1 : 0.6)
            } else {
                PlainPage(title: Copy.Rules.title, text: Copy.Rules.macNotReachable)
            }
        case let .decisions(ids):
            if let client = app.client {
                DecisionsView(client: client, sessionIDs: ids, window: window, app: app)
                    .id(ids)
                    .id(app.connectionGeneration)
            } else {
                PlainPage(title: Copy.Decisions.title, text: APIError.notConfigured.localizedDescription)
            }
        case .mac:
            MacView()
        }
    }

    /// A folder starts a session there. Files are only taken by the message box.
    private func drop(_ providers: [NSItemProvider]) -> Bool {
        guard !window.isSingle else { return false }
        DroppedFiles.read(providers) { files, _ in
            guard let folder = files.first(where: DroppedFiles.isFolder) else { return }
            window.startNew(folder: folder.path)
        }
        return true
    }
}

/// The edge of the side panel, to make it wider or narrower.
private struct SideHandle: View {
    @Binding var width: Double
    let current: CGFloat
    let maximum: CGFloat
    @FocusState private var focused: Bool
    @State private var start: CGFloat?

    var body: some View {
        (focused ? HG.accent : HG.rule)
            .frame(width: focused ? 3 : 1)
            .frame(width: 9)
            .contentShape(Rectangle())
            .onHover { $0 ? NSCursor.resizeLeftRight.push() : NSCursor.pop() }
            .gesture(
                DragGesture(minimumDistance: 1, coordinateSpace: .global)
                    .onChanged { drag in
                        let from = start ?? current
                        start = from
                        width = from - drag.translation.width
                    }
                    .onEnded { _ in start = nil }
            )
            .offset(x: -4)
            .focusable()
            .focused($focused)
            .onKeyPress(.leftArrow) { adjust(24); return .handled }
            .onKeyPress(.rightArrow) { adjust(-24); return .handled }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Copy.Screen.labelSidePanel)
            .accessibilityValue("\(Int(current.rounded())) points")
            .accessibilityAdjustableAction { adjust($0 == .increment ? 24 : -24) }
    }

    private func adjust(_ delta: CGFloat) {
        width = min(maximum, max(WindowSpace.smallestSide, current + delta))
    }
}

/// Moves the window like a title bar.
struct WindowDragArea: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { Area() }
    func updateNSView(_ view: NSView, context: Context) {}

    private final class Area: NSView {
        override func mouseDown(with event: NSEvent) {
            if event.clickCount == 2 {
                window?.performZoom(nil)
            } else {
                window?.performDrag(with: event)
            }
        }
    }
}

/// Whether the list of sessions stands at the left. A panel can leave no room for it.
struct ListPlace: Equatable {
    var isShown = true
    var isGivenUp = false
}

extension EnvironmentValues {
    @Entry var listPlace = ListPlace()
}

/// Closes the panel at the right, whether it belongs to a session or to a project.
@MainActor private func closePanel(of window: WindowModel, _ app: AppModel) {
    if window.sessionID != nil, window.hasSide { return window.closeSide() }
    guard let path = window.projectPath, let side = window.projectSide, let work = app.projectWork(for: path) else { return }
    ProjectSidePanel.close(work: work, side: side, window: window)
}

/// The line at the top of the middle and of the side panel.
struct TopBar<Content: View>: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.listPlace) private var list

    /// Off in the side panel while the conversation stands left of it.
    var isLeading = true
    var hasRule = true
    /// It grows where there is more than one line of quiet text.
    var height: CGFloat = 52
    @ViewBuilder let content: Content

    var body: some View {
        let isBare = isLeading && (window.isSingle || !list.isShown)
        HStack(spacing: 14) {
            if isBare, !window.isSingle {
                SidebarButton(isOpen: false) {
                    window.showsSidebar = true
                    if list.isGivenUp { closePanel(of: window, app) }
                }
            }
            content
        }
        // Room for the window's own three buttons.
        .padding(.leading, isBare && !window.isFullScreen ? (window.isSingle ? 96 : 84) : 20)
        .padding(.trailing, 16)
        .padding(.vertical, height > 52 ? 8 : 0)
        .frame(minHeight: height)
        .background { WindowDragArea() }
        .overlay(alignment: .bottom) { if hasRule { Rule() } }
    }
}

/// A page with a few words and nothing to do.
struct PlainPage: View {
    let title: String
    let text: String

    var body: some View {
        VStack(spacing: 0) {
            TopBar(hasRule: false) { Spacer() }
            Spacer()
            VStack(spacing: 8) {
                Text(title).type(.macTitle).foregroundStyle(HG.ink)
                Text(text).type(.macBody).foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.center)
            .padding(40)
            Spacer()
            Spacer()
        }
        .frame(maxWidth: .infinity)
    }
}

private struct WeakObserverBox<Object: AnyObject>: @unchecked Sendable {
    weak var value: Object?
}

/// Keeps `WindowModel.activeKeyContext` synced with AppKit's KVO-compliant `firstResponder`.
private struct WindowResponderObserver: NSViewRepresentable {
    let model: WindowModel

    func makeNSView(context: Context) -> ObserverView {
        let view = ObserverView()
        view.model = model
        return view
    }

    func updateNSView(_ view: ObserverView, context: Context) {
        view.model = model
        view.sync()
    }

    static func dismantleNSView(_ view: ObserverView, coordinator: ()) {
        view.stop()
    }

    final class ObserverView: NSView {
        weak var model: WindowModel?
        private weak var observedWindow: NSWindow?
        private var observation: NSKeyValueObservation?

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            attach(to: window)
        }

        func stop() {
            observation?.invalidate()
            observation = nil
            observedWindow = nil
            model = nil
        }

        func sync() {
            model?.updateResponder(from: observedWindow?.firstResponder)
        }

        private func attach(to nextWindow: NSWindow?) {
            guard observedWindow !== nextWindow else {
                sync()
                return
            }
            observation?.invalidate()
            observation = nil
            observedWindow = nextWindow
            guard let nextWindow else { return }
            observation = nextWindow.observe(\.firstResponder, options: [.initial, .new]) { [weak self] _, _ in
                let box = WeakObserverBox(value: self)
                MainActor.assumeIsolated {
                    box.value?.sync()
                }
            }
        }
    }
}

private struct RulesWatcher: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Color.clear
            .task(id: scenePhase == .active && app.isConnected ? app.connectionGeneration : -1) {
                if scenePhase == .active && app.isConnected { await app.watchRules() }
            }
    }
}
