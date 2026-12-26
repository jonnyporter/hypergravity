import SwiftUI

enum SettingsPage: String, CaseIterable, Identifiable {
    case general, agents, models, colors, connection, keyboard

    var id: String { rawValue }

    var title: String {
        switch self {
        case .general: return "General"
        case .agents: return Copy.Agents.name
        case .models: return Copy.Models.settingsName
        case .colors: return "Colors"
        case .connection: return "Connection"
        case .keyboard: return "Keyboard"
        }
    }

    static let key = "SettingsPage"
}

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @AppStorage(SettingsPage.key) private var page = SettingsPage.general

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                // Read here: inside the loop a change of the page was not always noticed.
                let chosen = page
                // An older helper knows no agents.
                ForEach(SettingsPage.allCases.filter { $0 != .agents || !app.agents.isEmpty || $0 == chosen }) { item in
                    PageRow(title: item.title, isChosen: item == chosen) { page = item }
                }
                Spacer()
            }
            .padding(12)
            .frame(width: 170)
            HG.rule.frame(width: 1)
            Group {
                switch page {
                case .general: GeneralPage()
                case .agents: AgentsPage()
                case .models: ModelSettingsView()
                case .colors: ColorsPage()
                case .connection: ConnectionPage()
                case .keyboard: KeyboardPage()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .frame(width: 780, height: 560)
        .windowLife()
        .macLook()
    }
}

private struct PageRow: View {
    let title: String
    let isChosen: Bool
    let onChoose: () -> Void

    var body: some View {
        Button(action: onChoose) {
            Text(title)
                .type(isChosen ? .macRowStrong : .macRow)
                .foregroundStyle(isChosen ? HG.ink : HG.muted)
                .padding(.horizontal, 12)
                .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
                .background { RoundedRectangle(cornerRadius: 9).fill(isChosen ? HG.accentSoft : .clear) }
        }
        .buttonStyle(.row)
        .accessibilityAddTraits(isChosen ? .isSelected : [])
    }
}

/// A page's own margins, and scrolling when the text is set large.
struct PageScroll<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) { content }
                .padding(28)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .scrollBounceBehavior(.basedOnSize)
    }
}

// MARK: - Agents

/// Claude Code, Codex and Antigravity: which of them can work here, and what the others need.
private struct AgentsPage: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        PageScroll {
            Text(Copy.Agents.note)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 16)
            ForEach(app.agents) { agent in
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .firstTextBaseline, spacing: 16) {
                        Text(agent.name).type(.macRowStrong).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                        Spacer()
                        if let standing = agent.standing { Text(standing).type(.macNote).foregroundStyle(HG.muted) }
                    }
                    if agent.state == .ready {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(agent.usage, id: \.name) { Text($0.words()) }
                            ForEach(agent.notes, id: \.self) { Text.marked($0, code: Sized.mono, HG.muted) }
                        }
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    } else if agent.state != .checking {
                        AgentSetup(
                            agent: agent, isFilled: false,
                            signIn: { await app.signIn(to: agent.id) },
                            stop: { await app.stopSigningIn(to: agent.id) },
                            lookAgain: { await app.lookForAgents() }
                        )
                    }
                }
                .padding(.vertical, 16)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
            }
        }
        .task { await app.watchAgents() }
    }
}

// MARK: - General

private struct GeneralPage: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var preferences = app.preferences
        PageScroll {
            OpenAtStartRow(hasRule: false)
            SwitchRow(title: MacWords.staysInMenuBar, note: MacWords.staysInMenuBarNote, isOn: $preferences.showsMenuBarItem)
            SwitchRow(
                title: "Keep Mac awake while working",
                note: "Only while a session is working. A sleeping Mac can’t be reached from your phone. The screen may go dark.",
                isOn: $preferences.keepsAwake
            )
            .onChange(of: preferences.keepsAwake) { _, _ in app.updateKeepAwake() }

            NotificationsSection()

            MacLabel("Quick question").padding(.top, 24).padding(.bottom, 6)
            SwitchRow(
                title: "Ask from any app",
                note: "Opens a small window for one question. Reads files and answers. Changes nothing.",
                isOn: $preferences.hasQuickQuestion
            )
            if preferences.hasQuickQuestion {
                HStack {
                    Text("Shortcut").type(.macRow).foregroundStyle(HG.ink)
                    Spacer()
                    KeyRecorder(choice: $preferences.quickQuestionKey)
                }
                .frame(minHeight: 46)
                .overlay(alignment: .top) { Rule() }
            }

            if let tool = TerminalTool.ofThisApp { TerminalRow(tool: tool) }

            if let settings = app.settings {
                MacLabel("Your phone").padding(.top, 24).padding(.bottom, 6)
                HStack(spacing: 12) {
                    MacRowText(title: "Default folder", note: PathWords.short(settings.defaultWorkspace))
                    Button("Choose") {
                        FolderPanel.choose(from: settings.defaultWorkspace) { folder in
                            Task { await app.change(HelperSettingsChange(defaultWorkspace: folder)) }
                        }
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                }
                .frame(minHeight: 50)
                .overlay(alignment: .top) { Rule() }
            }
        }
    }
}

/// Single 3-stop notification choice for this Mac.
private struct NotificationsSection: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var preferences = app.preferences
        MacLabel(NotificationCopy.title).padding(.top, 24).padding(.bottom, 6)
        VStack(alignment: .leading, spacing: 10) {
            SegmentRow(
                label: NotificationCopy.title,
                options: NotificationChoice.allCases,
                selection: $preferences.notifications,
                minHeight: 30
            ) { NotificationPolicy.title(for: $0) }
            .onChange(of: preferences.notifications) { _, _ in app.notificationsPreferenceChanged() }

            Text(NotificationPolicy.note(for: preferences.notifications))
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            if app.notificationPermission == .denied {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(NotificationCopy.osOff)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Button(NotificationCopy.openSettings) { Outside.openNotificationsSettings() }
                            .buttonStyle(.macQuiet(HG.accentText, .macRow))
                            .fixedSize()
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(NotificationCopy.osOff)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                        Button(NotificationCopy.openSettings) { Outside.openNotificationsSettings() }
                            .buttonStyle(.macQuiet(HG.accentText, .macRow))
                            .fixedSize()
                    }
                }
                .padding(.top, 2)
            }
        }
        .padding(.top, 10)
        .overlay(alignment: .top) { Rule() }
        .onAppear { app.refreshNotificationPermission() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            app.refreshNotificationPermission()
        }
    }
}

/// `hyg`, and where it is.
private struct TerminalRow: View {
    let tool: TerminalTool
    @State private var state: TerminalTool.State = .missing
    @State private var problem: String?

    var body: some View {
        MacLabel("Terminal").padding(.top, 24).padding(.bottom, 6)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                MacRowText(title: "Hypergravity in Terminal", note: note, noteLines: nil)
                switch state {
                case .missing:
                    if tool.place != nil {
                        Button("Install hyg") { change { try tool.install() } }.buttonStyle(.macPill(isFilled: false, height: 28))
                    } else {
                        Button("Copy command") { Clipboard.copy(tool.command) }.buttonStyle(.macPill(isFilled: false, height: 28))
                    }
                case .installed:
                    Button("Remove") { change { tool.remove() } }.buttonStyle(.macPill(isFilled: false, height: 28))
                case .taken:
                    EmptyView()
                }
            }
            if let problem { Text(problem).type(.macNote).foregroundStyle(HG.bad).textSelection(.enabled) }
        }
        .padding(.vertical, 8)
        .frame(minHeight: 50)
        .overlay(alignment: .top) { Rule() }
        .onAppear { state = tool.state }
    }

    private var note: String {
        switch state {
        case .missing:
            let what = "Run hyg from any folder to start sessions, follow progress, and get answers."
            return tool.place == nil ? "\(what) Installing requires your password, so run the command yourself." : what
        case let .installed(place): return "Run hyg from any folder. Installed at \(PathWords.short(place))."
        case let .taken(path): return "Another program already uses hyg at \(PathWords.short(path))."
        }
    }

    private func change(_ action: () throws -> Void) {
        problem = nil
        do { try action() } catch { problem = error.localizedDescription }
        state = tool.state
    }
}

/// Whether the relay answers. It gets a moment before anyone reads that it does not.
private struct RelayLine: View {
    @Environment(AppModel.self) private var app
    let isConnected: Bool
    @State private var hasWaited = false

    var body: some View {
        Text(isConnected ? Copy.Relay.connected : hasWaited ? Copy.Relay.noAnswer : Copy.Relay.connecting)
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .padding(.bottom, 10)
            .task {
                for _ in 0..<4 where !isConnected {
                    try? await Task.sleep(for: .seconds(2))
                    guard !Task.isCancelled else { return }
                    app.refresh(all: true)
                }
                hasWaited = true
            }
    }
}

/// Shows the keys and takes new ones after a click.
private struct KeyRecorder: View {
    @Binding var choice: KeyChoice
    @State private var monitor: Any?

    var body: some View {
        HStack(spacing: 12) {
            if monitor == nil, choice != .original {
                Button("Reset to \(KeyChoice.original.text)") { choice = .original }.buttonStyle(.macQuiet())
            }
            Button(monitor == nil ? choice.text : "Press new shortcut") { monitor == nil ? start() : stop() }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .accessibilityLabel("Quick question shortcut")
                .accessibilityValue(monitor == nil ? choice.text : "Press new shortcut")
        }
        .onDisappear(perform: stop)
    }

    private func start() {
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            if event.keyCode == 53 {
                stop()
            } else if let new = KeyChoice(event) {
                choice = new
                stop()
            }
            return nil
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
    }
}

// MARK: - Colors

private struct ColorsPage: View {
    var body: some View {
        VStack(spacing: 0) {
            ColorPreview(side: 28).padding(.top, 24)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ColorChoices()
                    OriginalColorsButton()
                }
                .padding(28)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }
}

// MARK: - Connection

private struct ConnectionPage: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        PageScroll {
            helper
            if let settings = app.settings {
                MacLabel("Phones").padding(.top, 24).padding(.bottom, 6)
                SwitchRow(
                    title: "Reach this Mac from anywhere",
                    note: "Uses an end-to-end encrypted relay that only forwards sealed messages and can’t read them. When off, phones connect only on the same network.",
                    isOn: Binding(get: { settings.relayEnabled }, set: { on in Task { await app.change(HelperSettingsChange(relayEnabled: on)) } })
                )
                if settings.relayEnabled {
                    RelayLine(isConnected: settings.relayConnected)
                }
            } else if app.isOldHelper {
                Text("Hypergravity on your Mac is an older version. Change its settings in Terminal.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 16)
            }
            PhonesRow()
            if let problem = app.problem { ProblemLine(text: problem) { app.problem = nil }.padding(.top, 16) }
        }
        .onAppear { app.refresh(all: true) }
    }

    @ViewBuilder
    private var helper: some View {
        if let notice = HelperNotice(app.supervisor.state) {
            NoticeView(notice: notice)
        } else {
            HStack(spacing: 12) {
                switch app.supervisor.state {
                case let .running(running) where running.owner == .app:
                    MacRowText(title: "Running in this app", note: "Port \(running.port). Stops when you quit.")
                case let .running(running):
                    MacRowText(
                        title: "Running outside this app",
                        note: "Hypergravity \(running.version) was already running on port \(running.port), possibly from Terminal. This app uses it and leaves it running.",
                        noteLines: nil
                    )
                default:
                    MacRowText(title: "Starting", note: "One moment")
                }
                Button("Show log") { Outside.showInFinder(app.supervisor.files.log.path) }.buttonStyle(.macQuiet())
            }
        }
    }
}

private struct PhonesRow: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let phone = app.phones.first(where: \.connected)
        HStack(spacing: 12) {
            MacRowText(title: phone == nil ? "No phone connected" : "Phone connected", note: phone?.place)
            Button("Pair a phone") { Desk.shared.openPairing() }.buttonStyle(.macPill(isFilled: false, height: 28))
        }
        .frame(minHeight: 50)
        .overlay(alignment: .top) { Rule() }
    }
}

// MARK: - Keyboard

/// Every key the app knows, from the same list as the menus.
private struct KeyboardPage: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        PageScroll {
            Grid(alignment: .topLeading, horizontalSpacing: 36, verticalSpacing: 28) {
                GridRow {
                    group(.sessions, extra: ("Open sessions 1 to 9", "⌘1 to ⌘9"))
                    group(.message, extra: ("New line", "⌥Return"))
                }
                GridRow {
                    group(.window)
                    group(.more, extra: app.preferences.hasQuickQuestion ? ("Quick question", app.preferences.quickQuestionKey.text) : nil)
                }
            }
        }
    }

    private func group(_ group: AppCommand.Group, extra: (String, String)? = nil) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(group.rawValue).padding(.bottom, 6)
            ForEach(group.commands) { row($0.explanation, $0.keys) }
            if let extra { row(extra.0, extra.1) }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private func row(_ title: String, _ keys: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(title).type(.macNote).foregroundStyle(HG.ink).frame(maxWidth: .infinity, alignment: .leading)
            Text(keys).type(.macNote).foregroundStyle(HG.muted).fixedSize()
        }
        .padding(.vertical, 6)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}
