import AppKit
import SwiftUI
import UniformTypeIdentifiers

enum SettingsPage: String, CaseIterable, Identifiable {
    case general, permissions, thisMac, models, agents, voice, colors, connection, language, keyboard, computer, limits, places, trackers

    static var allCases: [Self] {
        pages(for: .shared)
    }

    static func pages(for language: AppLanguage) -> [Self] {
        var pages: [Self] = [
            .general, .permissions, .computer, .voice, .colors, .limits, .places,
            .thisMac, .models, .agents, .connection
        ]
        if language.available.count > 1 { pages.append(.language) }
        return pages + [.keyboard, .trackers]
    }

    var id: String { rawValue }

    var title: String {
        switch self {
        case .permissions: return Copy.Permissions.title
        case .general: return Copy.Screen.labelGeneral
        case .thisMac: return Copy.List.thisMac
        case .models: return Copy.Models.settingsName
        case .agents: return Copy.Agents.name
        case .voice: return Copy.Voices.title
        case .colors: return Copy.Screen.labelColors
        case .connection: return Copy.Screen.labelConnection
        case .language: return Copy.Language.title
        case .keyboard: return Copy.Screen.labelKeyboard
        case .computer: return Copy.Computer.switchName
        case .limits: return Copy.Limits.heading
        case .places: return Copy.Places.otherComputers
        case .trackers: return Copy.MovingIn.trackersTitle
        }
    }

    static let key = "SettingsPage"
}

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @AppStorage(SettingsPage.key) private var page = SettingsPage.general

    var body: some View {
        HStack(spacing: 0) {
            let chosen = SettingsPage.allCases.contains(page) ? page : .general
            VStack(alignment: .leading, spacing: 0) {
                ScrollViewReader { reader in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 2) {
                            ForEach(SettingsPage.allCases) { item in
                                PageRow(title: item.title, isChosen: item == chosen) { page = item }
                                    .id(item)
                            }
                        }
                        .padding(12)
                    }
                    .scrollBounceBehavior(.basedOnSize)
                    .onAppear { reader.scrollTo(chosen) }
                    .onChange(of: chosen) { _, next in reader.scrollTo(next) }
                }
                if !AboutView.version.isEmpty {
                    Text(Copy.Screen.labelVersion(AboutView.version))
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .textSelection(.enabled)
                        .padding(.horizontal, 22)
                        .padding(.vertical, 10)
                }
            }
            .frame(width: 216)
            HG.rule.frame(width: 1)
            Group {
                switch page {
                case .general: GeneralPage()
                case .permissions: PermissionSettings()
                case .thisMac: ThisMacPage()
                case .models: ModelSettingsView()
                case .agents: AgentsPage()
                case .voice: VoiceSettingsPage()
                case .limits: limits
                case .places: PageScroll { PlacesView() }
                case .colors: ColorsPage()
                case .connection: ConnectionPage()
                case .language:
                    if AppLanguage.shared.available.count > 1 { LanguageSettingsView() } else { GeneralPage() }
                case .keyboard: KeyboardPage()
                case .computer: ComputerSettingsPage()
                case .trackers: TrackersSettingsView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .frame(width: 780, height: 560)
        .windowLife()
        .macLook()
    }

    private var limits: some View {
        PageScroll {
            let limits = PlanLimits(agents: app.agents, workers: app.workers?.agents ?? [])
            if !app.isConnected || app.client == nil {
                Text(Copy.Screen.labelNotConnected).type(.macRow).foregroundStyle(HG.muted)
                Button(Copy.Screen.labelConnection) { page = .connection }.plainButton(HG.accentText)
            } else if limits.isEmpty {
                Text(Copy.Chooser.limitUnknown).type(.macRow).foregroundStyle(HG.muted)
                Button(Copy.Agents.name) { page = .agents }.plainButton(HG.accentText)
            } else {
                PlanLimitsTable(limits: limits, text: .macRow, note: .macNote)
            }
        }
        .modifier(WatchAgents(andLimits: true))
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
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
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

// MARK: - Voice

private struct VoiceSettingsPage: View {
    @Environment(AppModel.self) private var app
    private let voices = MacVoices.shared

    var body: some View {
        PageScroll {
            DictationSettings()
            if app.isConnected, app.client != nil {
                VoicesPage(voices: voices)
                VoicesFoot(voices: voices).padding(.top, 26)
            } else {
                Text(Copy.Screen.labelNotConnected).type(.macRow).foregroundStyle(HG.muted)
            }
        }
    }
}

// MARK: - General

struct SlingshotSettings: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var preferences = app.preferences
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Slingshot.name).padding(.top, 24).padding(.bottom, 6)
            SwitchRow(title: Copy.Slingshot.title, note: Copy.Slingshot.note, isOn: $preferences.hasSlingshot)
            if preferences.hasSlingshot {
                SwitchRow(title: Copy.Slingshot.listen, note: Copy.Slingshot.listenNote, isOn: $preferences.listensSlingshot)
                SwitchRow(title: Copy.Slingshot.readAloud, note: Copy.Slingshot.readAloudNote, isOn: $preferences.readsSlingshot)
                SwitchRow(title: Copy.Slingshot.strictPermissions, note: Copy.Slingshot.strictPermissionsNote, isOn: $preferences.slingshotStrict)
                HStack {
                    Text(Copy.Screen.labelShortcut).type(.macRow).foregroundStyle(HG.ink)
                    Spacer()
                    Button(app.slingshotIsOn ? Copy.Slingshot.stop : Copy.Slingshot.open) { Desk.shared.onSlingshot() }
                        .buttonStyle(.macPill(isFilled: false))
                    KeyRecorder(choice: $preferences.slingshotKey, original: .slingshot, label: Copy.Slingshot.name)
                }
                .frame(minHeight: 46)
                .overlay(alignment: .top) { Rule() }
            }
        }
    }
}

private struct GeneralPage: View {
    @AppStorage(NextPrompt.key) private var suggests = true
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var preferences = app.preferences
        PageScroll {
            MacLabel(Copy.Freely.startsIn).padding(.bottom, 6)
            ReachPicker(mode: app.startMode, bypassModes: app.status?.bypassModes == true, label: Copy.Freely.startsIn) { mode in
                Task { await app.setStartMode(mode) }
            }
            .padding(.bottom, 14)
            OpenAtStartRow(hasRule: false)
            if let setting = app.settings?.checkFinishedWork.flatMap(AskedSetting.init) {
                MacLabel(Copy.Finished.setting).padding(.top, 10).padding(.bottom, 4)
                SegmentRow(
                    label: Copy.Finished.setting, options: AskedSetting.allCases,
                    selection: Binding(
                        get: { setting },
                        set: { new in Task { await app.change(HelperSettingsChange(checkFinishedWork: new.rawValue)) } }
                    ),
                    minHeight: 30
                ) { $0.title }
                Text(Copy.Finished.settingWhy)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 8)
            }
            SwitchRow(title: Copy.Screen.nextPrompt, note: Copy.Screen.nextPromptNote, isOn: $suggests)
            SwitchRow(title: MacWords.staysInMenuBar, note: MacWords.staysInMenuBarNote, isOn: $preferences.showsMenuBarItem)
            SwitchRow(
                title: Copy.Screen.labelKeepMacAwakeWhileWorking,
                note: Copy.Screen.labelOnlyWhileASessionIsWorkingA,
                isOn: $preferences.keepsAwake
            )
            .onChange(of: preferences.keepsAwake) { _, _ in app.updateKeepAwake() }

            SlingshotSettings()
            NotificationsSection()
            GlanceSettings()
            UpdateSettings(updates: MacUpdates.shared)

            MacLabel(Copy.Screen.labelQuickQuestion).padding(.top, 24).padding(.bottom, 6)
            SwitchRow(
                title: Copy.Screen.labelAskFromAnyApp,
                note: Copy.Screen.labelOpensASmallWindowForOneQuestion,
                isOn: $preferences.hasQuickQuestion
            )
            if preferences.hasQuickQuestion {
                HStack {
                    Text(Copy.Screen.labelShortcut).type(.macRow).foregroundStyle(HG.ink)
                    Spacer()
                    KeyRecorder(choice: $preferences.quickQuestionKey, original: .original, label: Copy.Screen.labelQuickQuestionShortcut)
                }
                .frame(minHeight: 46)
                .overlay(alignment: .top) { Rule() }
            }

            if let tool = TerminalTool.ofThisApp { TerminalRow(tool: tool) }

            if let settings = app.settings {
                MacLabel(Copy.Screen.labelYourPhone).padding(.top, 24).padding(.bottom, 6)
                HStack(spacing: 12) {
                    MacRowText(title: Copy.Screen.labelDefaultFolder, note: PathWords.short(settings.defaultWorkspace))
                    Button(Copy.Screen.labelChoose) {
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
        MacLabel(Copy.Screen.labelTerminal).padding(.top, 24).padding(.bottom, 6)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                MacRowText(title: Copy.Screen.labelHypergravityInTerminal, note: note, noteLines: nil)
                switch state {
                case .missing:
                    if tool.place != nil {
                        Button(Copy.Screen.labelInstallHyg) { change { try tool.install() } }.buttonStyle(.macPill(isFilled: false, height: 28))
                    } else {
                        CopyButton(label: Copy.Screen.labelCopyCommand) { Clipboard.copy(tool.command) }
                    }
                case .installed:
                    Button(Copy.Screen.labelRemove) { change { tool.remove() } }.buttonStyle(.macPill(isFilled: false, height: 28))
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
            let what = Copy.Screen.labelRunHygFromAnyFolderToStart
            return tool.place == nil ? Copy.Screen.labelInstallingRequiresYourPasswordSoRunThe("\(what)") : what
        case let .installed(place): return Copy.Screen.labelRunHygFromAnyFolderInstalledAt("\(PathWords.short(place))")
        case let .taken(path): return Copy.Screen.labelAnotherProgramAlreadyUsesHygAt("\(PathWords.short(path))")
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
    let original: KeyChoice
    let label: String
    @State private var monitor: Any?

    var body: some View {
        HStack(spacing: 12) {
            if monitor == nil, choice != original {
                Button(Copy.Screen.labelResetTo(original.text)) { choice = original }.buttonStyle(.macQuiet())
            }
            Button(monitor == nil ? choice.text : Copy.Screen.labelPressNewShortcut) { monitor == nil ? start() : stop() }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .accessibilityLabel(label)
                .accessibilityValue(monitor == nil ? choice.text : Copy.Screen.labelPressNewShortcut)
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

// MARK: - Agents

private struct AgentsPage: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    private enum PendingRemoval: Identifiable {
        case account(AgentInfo)
        case acp(AgentInfo)
        case endpoint(AgentInfo)

        var id: String {
            switch self {
            case let .account(agent): return "account:\(agent.id)"
            case let .acp(agent): return "acp:\(agent.id)"
            case let .endpoint(agent): return "endpoint:\(agent.id)"
            }
        }

        var title: String {
            switch self {
            case let .account(agent): return Copy.Agents.removeAccountQuestion(agent.displayName)
            case let .acp(agent): return Copy.Screen.labelRemoveSessionsStay("\(agent.displayName)") // words: draft
            case let .endpoint(agent): return Copy.Agents.removeEndpointQuestion(agent.displayName)
            }
        }
    }

    private enum EndpointSheetMode: Identifiable {
        case add
        case edit(AgentInfo)

        var id: String {
            switch self {
            case .add: return "add"
            case let .edit(agent): return "edit:\(agent.id)"
            }
        }
    }

    @State private var accountSheetMaker: String?
    @State private var showsACPSheet = false
    @State private var endpointSheetMode: EndpointSheetMode?
    @State private var pendingRemoval: PendingRemoval?
    @State private var rowProblem: String?
    @State private var copiedText: String?

    /// Said once at the top. Until the first answer nobody knows, and nothing is said.
    private var isOlderThanAccounts: Bool {
        app.hasOverview && (app.isOldHelper || app.agentManagementUnsupported)
    }

    private var managementDisabled: Bool {
        app.isOldHelper || app.agentManagementUnsupported || app.isMutatingAgent
    }

    var body: some View {
        PageScroll {
            if let rowProblem {
                ProblemLine(text: rowProblem) { self.rowProblem = nil }
                    .padding(.bottom, 16)
            }

            installedSection
            if !isOlderThanAccounts {
                customACPSection
                customEndpointsSection
                externalAgentsSection
            }
        }
        .onAppear {
            app.refresh(all: true)
            Task { await app.loadExternalMCP() }
        }
        .onChange(of: app.isConnected) { wasConnected, nowConnected in
            if !wasConnected && nowConnected {
                app.refresh(all: true)
                Task { await app.loadExternalMCP() }
            }
        }
        .modifier(WatchAgents())
        .sheet(isPresented: Binding(get: { accountSheetMaker != nil }, set: { if !$0 { accountSheetMaker = nil } })) {
            if let maker = accountSheetMaker {
                AddAccountSheet(
                    initialKind: maker,
                    makers: AgentManagementSupport.installedAgents(in: app.agents).filter {
                        AgentManagementSupport.supportsAccounts($0.id)
                    }
                )
            }
        }
        .sheet(isPresented: $showsACPSheet) {
            AddACPSheet()
        }
        .sheet(item: $pendingRemoval) { target in
            SureLocal(Sure(title: target.title, action: Copy.Agents.remove, facts: [],
                           undo: Copy.Agents.addAgain, reversible: true, destructive: true)) {
                performRemoval(target)
            }
        }
        .sheet(item: $endpointSheetMode) { mode in
            switch mode {
            case .add: EndpointSheet(existing: nil)
            case let .edit(agent): EndpointSheet(existing: agent)
            }
        }
    }

    // MARK: - Installed agents

    @ViewBuilder
    private var installedSection: some View {
        let builtIns = AgentManagementSupport.installedAgents(in: app.agents)
        let orphaned = AgentManagementSupport.orphanedAccounts(in: app.agents)
        MacLabel(Copy.Agents.installedAgentsHeading)
            .padding(.bottom, 6)
        Text(Copy.Agents.note)
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 10)

        if isOlderThanAccounts && !app.isOldHelper {
            olderHelperRow
        }

        if builtIns.isEmpty && orphaned.isEmpty {
            if !app.agentManagementUnsupported || app.isOldHelper {
                Text(app.isOldHelper ? Copy.Agents.olderHelper : Copy.FirstStart.noAgentsFound)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
        } else {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(builtIns) { agent in
                    installedAgentRow(agent)
                }
                ForEach(orphaned) { account in
                    orphanedAccountRow(account)
                }
            }
        }
        Rule()
    }

    private func orphanedAccountRow(_ account: AgentInfo) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            agentInfoBlock(account, trailingAction: {
                if !app.isOldHelper && !app.agentManagementUnsupported {
                    Button(Copy.Agents.remove) {
                        pendingRemoval = .account(account)
                    }
                    .buttonStyle(.macQuiet(HG.bad))
                    .disabled(managementDisabled)
                    .fixedSize()
                }
            })
        }
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private func installedAgentRow(_ agent: AgentInfo) -> some View {
        let accounts = AgentManagementSupport.accounts(for: agent.id, in: app.agents)
        let supportsAccounts = AgentManagementSupport.supportsAccounts(agent.id)

        return VStack(alignment: .leading, spacing: 10) {
            agentInfoBlock(agent)

            if !accounts.isEmpty {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(accounts) { account in
                        VStack(alignment: .leading, spacing: 8) {
                            agentInfoBlock(account, trailingAction: {
                                if !app.isOldHelper && !app.agentManagementUnsupported {
                                    Button(Copy.Agents.remove) {
                                        pendingRemoval = .account(account)
                                    }
                                    .buttonStyle(.macQuiet(HG.bad))
                                    .disabled(managementDisabled)
                                    .fixedSize()
                                }
                            })
                        }
                        .padding(.leading, 16)
                        .padding(.vertical, 10)
                        .overlay(alignment: .top) { Rule().padding(.leading, 16) }
                    }
                }
            }

            if supportsAccounts {
                if !app.isOldHelper && !app.agentManagementUnsupported {
                    Button(Copy.Agents.addAccount) {
                        accountSheetMaker = agent.id
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(managementDisabled)
                    .fixedSize()
                }
            }
        }
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    // MARK: - Custom ACP agents

    @ViewBuilder
    private var customACPSection: some View {
        let acps = AgentManagementSupport.customACPAgents(in: app.agents)
        sectionHeader(Copy.Agents.customACPHeading) {
            if !app.isOldHelper && !app.agentManagementUnsupported {
                Button(Copy.Agents.addACP) { showsACPSheet = true }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(managementDisabled)
                    .fixedSize()
            }
        }
        .padding(.top, 28)
        .padding(.bottom, 6)

        if acps.isEmpty {
            if !app.isOldHelper && !app.agentManagementUnsupported {
                emptySectionRow(Copy.Agents.noCustomACPYet)
            }
        } else {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(acps) { agent in
                    VStack(alignment: .leading, spacing: 8) {
                        agentInfoBlock(agent, trailingAction: {
                            if !app.isOldHelper && !app.agentManagementUnsupported {
                                Button(Copy.Agents.remove) {
                                    pendingRemoval = .acp(agent)
                                }
                                .buttonStyle(.macQuiet(HG.bad))
                                .disabled(managementDisabled)
                                .fixedSize()
                            }
                        })
                    }
                    .padding(.vertical, 14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                }
            }
        }
        Rule()
    }

    // MARK: - Custom endpoints

    @ViewBuilder
    private var customEndpointsSection: some View {
        let endpoints = AgentManagementSupport.customEndpoints(in: app.agents)
        sectionHeader(Copy.Agents.customEndpointsHeading) {
            if !app.isOldHelper && !app.agentManagementUnsupported {
                Button(Copy.Agents.addEndpoint) { endpointSheetMode = .add }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(managementDisabled)
                    .fixedSize()
            }
        }
        .padding(.top, 28)
        .padding(.bottom, 6)

        Text(Copy.Agents.endpointKeyNote)
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 10)

        if endpoints.isEmpty {
            if !app.isOldHelper && !app.agentManagementUnsupported {
                emptySectionRow(Copy.Agents.noCustomEndpointsYet)
            }
        } else {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(endpoints) { endpoint in
                    endpointRow(endpoint)
                }
            }
        }
        Rule()
    }

    private func endpointRow(_ endpoint: AgentInfo) -> some View {
        let summary = AgentRowSummary(endpoint)
        let isTesting = app.testingEndpointIDs.contains(endpoint.id)
        let testResult = app.endpointTestResults[endpoint.id]

        return VStack(alignment: .leading, spacing: 8) {
            agentHeader(summary: summary)
            if let meta = summary.endpointMeta {
                Text(verbatim: meta)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !endpoint.defaultModel.isEmpty {
                Text(verbatim: endpoint.defaultModel)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let detail = summary.endpointDetail {
                Text(verbatim: detail)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let testResult {
                ProblemLine(text: testResult.statusMessage(hasKey: endpoint.hasKey), isProblem: !testResult.ok) {
                    app.dismissEndpointTest(id: endpoint.id)
                }
            }
            if !app.isOldHelper && !app.agentManagementUnsupported {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 14) {
                        endpointButtons(endpoint, isTesting: isTesting)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        endpointButtons(endpoint, isTesting: isTesting)
                    }
                }
            }
        }
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func endpointButtons(_ endpoint: AgentInfo, isTesting: Bool) -> some View {
        Button(isTesting ? Copy.Agents.checkingConnection : Copy.Agents.testConnection) {
            Task { await app.testEndpoint(id: endpoint.id) }
        }
        .buttonStyle(.macPill(isFilled: false, height: 28))
        .disabled(isTesting || managementDisabled)
        .fixedSize()
        Button(Copy.Agents.editEndpoint) {
            endpointSheetMode = .edit(endpoint)
        }
        .buttonStyle(.macQuiet(HG.accentText))
        .disabled(managementDisabled)
        .fixedSize()
        Button(Copy.Agents.remove) {
            pendingRemoval = .endpoint(endpoint)
        }
        .buttonStyle(.macQuiet(HG.bad))
        .disabled(managementDisabled)
        .fixedSize()
    }

    // MARK: - External agents (MCP)

    @ViewBuilder
    private var externalAgentsSection: some View {
        let trailing: String? = {
            guard let mcp = app.externalMCP, mcp.enabled, mcp.connectedClients > 0 else { return nil }
            return Copy.Agents.externalAgentsClients(mcp.connectedClients)
        }()
        MacLabel(Copy.Agents.externalAgentsHeading, trailing: trailing)
            .padding(.top, 28)
            .padding(.bottom, 6)

        if app.isOldHelper || app.externalMCPUnsupported {
            olderHelperRow
            Rule()
        } else if let mcp = app.externalMCP {
            VStack(alignment: .leading, spacing: 10) {
                Toggle(
                    isOn: Binding(
                        get: { mcp.enabled },
                        set: { next in Task { await app.setExternalMCP(enabled: next) } }
                    )
                ) {
                    MacRowText(title: mcp.standingText, note: mcp.noteText, noteLines: nil)
                }
                .toggleStyle(MacSwitchStyle())
                .disabled(app.isExternalMCPBusy)

                if mcp.enabled {
                    if let snippet = mcp.configSnippet {
                        Text(verbatim: snippet)
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                    } else {
                        Text(Copy.Agents.externalAgentsNoSetup)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 14) { mcpButtons(mcp) }
                        VStack(alignment: .leading, spacing: 6) { mcpButtons(mcp) }
                    }
                }

                if let problem = app.externalMCPProblem {
                    ProblemLine(text: problem) { app.dismissExternalMCPProblem() }
                } else if let notice = app.externalMCPNotice {
                    ProblemLine(text: notice, isProblem: false) { app.dismissExternalMCPNotice() }
                }
            }
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        } else if app.isLoadingExternalMCP {
            emptySectionRow(Copy.Agents.checking)
            Rule()
        } else if let problem = app.externalMCPProblem {
            VStack(alignment: .leading, spacing: 8) {
                ProblemLine(text: problem) { app.dismissExternalMCPProblem() }
                Button(Copy.Agents.tryAgain) {
                    Task { await app.loadExternalMCP() }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .disabled(!app.isConnected)
            }
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        } else if !app.isConnected {
            emptySectionRow(Copy.Agents.mcpDisconnected)
            Rule()
        } else {
            HStack(spacing: 12) {
                Text(Copy.Agents.externalAgentsUnloaded).type(.macRow).foregroundStyle(HG.muted)
                Spacer(minLength: 0)
                Button(Copy.Agents.tryAgain) {
                    Task { await app.loadExternalMCP() }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
            }
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    @ViewBuilder
    private func mcpButtons(_ mcp: ExternalMCPState) -> some View {
        let snippet = mcp.configSnippet ?? ""
        let isCopied = copiedText == snippet && !snippet.isEmpty
        Button(isCopied ? Copy.Agents.copied : Copy.Agents.copySetup, isCopied ? .check : .copy) {
            guard !snippet.isEmpty else { return }
            copyTemporarily(snippet)
        }
        .buttonStyle(.macPill(isFilled: false, height: 28))
        .disabled(!mcp.canCopySetup)
        .fixedSize()

        Button(Copy.Agents.resetAccessKey) {
            Task { await app.rotateExternalMCPKey() }
        }
        .buttonStyle(.macQuiet(HG.muted))
        .disabled(app.isExternalMCPBusy)
        .fixedSize()
    }

    // MARK: - Shared rows

    @ViewBuilder
    private func agentInfoBlock(_ agent: AgentInfo) -> some View {
        agentInfoBlock(agent) { EmptyView() }
    }

    @ViewBuilder
    private func agentInfoBlock<Trailing: View>(
        _ agent: AgentInfo,
        @ViewBuilder trailingAction: () -> Trailing
    ) -> some View {
        let summary = AgentRowSummary(agent)
        VStack(alignment: .leading, spacing: 8) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    agentHeader(summary: summary)
                    trailingAction()
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    agentHeader(summary: summary)
                    trailingAction()
                }
            }
            if summary.showsUsage {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                        Text(usage.words())
                    }
                    ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                        Text.marked(note, code: Sized.mono, HG.muted)
                    }
                }
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            }
            if summary.showsSetup {
                AgentSetup(
                    agent: agent,
                    client: app.client,
                    isFilled: false,
                    signIn: { await app.signIn(to: agent.id) },
                    stop: { await app.stopSigningIn(to: agent.id) },
                    lookAgain: { await app.lookForAgents() }
                )
            }
            if agent.canCheckUpdate == true, let client = app.client {
                AgentProgramButton(agent: agent, client: client, updating: true) { await app.lookForAgents() }
                    .id(agent.version)
            } else if summary.showsUpdateCopy, let updateCommand = agent.updateCommand {
                VStack(alignment: .leading, spacing: 6) {
                    if let outOfDateNote = summary.outOfDateNote {
                        Text.marked(outOfDateNote, code: Sized.mono, HG.muted)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    CopyButton(label: Copy.Agents.copyCommand) { Clipboard.copy(updateCommand) }
                }
            }
        }
    }

    @ViewBuilder
    private func agentHeader(summary: AgentRowSummary) -> some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: summary.title)
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .help(summary.title)
                    .accessibilityAddTraits(.isHeader)
                if let standing = summary.standing {
                    Text(standing)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: summary.title)
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .lineLimit(2)
                    .help(summary.title)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                if let standing = summary.standing {
                    Text(standing)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.trailing)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @ViewBuilder
    private func sectionHeader<Action: View>(_ title: String, @ViewBuilder action: () -> Action) -> some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(title)
                action()
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                MacLabel(title)
                action()
            }
        }
    }

    private var olderHelperRow: some View {
        emptySectionRow(Copy.Agents.olderHelper)
    }

    private func emptySectionRow(_ text: String) -> some View {
        Text(text)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
    }

    private func copyTemporarily(_ text: String) {
        Clipboard.copy(text)
        copiedText = text
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copiedText == text { copiedText = nil }
        }
    }

    private func performRemoval(_ target: PendingRemoval) {
        rowProblem = nil
        Task {
            let error: String?
            switch target {
            case let .account(agent): error = await app.removeAccount(id: agent.id)
            case let .acp(agent): error = await app.removeACP(id: agent.id)
            case let .endpoint(agent): error = await app.removeEndpoint(id: agent.id)
            }
            if let error { rowProblem = error }
        }
    }
}

private struct AddAccountSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let initialKind: String
    let makers: [AgentInfo]

    @State private var selectedKind: String
    @State private var label = ""
    @State private var problem: String?
    @State private var isSaving = false

    init(initialKind: String, makers: [AgentInfo]) {
        self.initialKind = initialKind
        self.makers = makers
        _selectedKind = State(initialValue: initialKind)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Agents.addAccountHeading)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Agents.addAccountNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            if makers.count > 1 {
                MacLabel(Copy.Agents.accountMakerLabel)
                    .padding(.top, 18)
                    .padding(.bottom, 6)
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(makers) { maker in
                            MacChoiceRow(
                                title: maker.name,
                                isOn: selectedKind == maker.id,
                                hasRule: maker.id != makers.first?.id
                            ) {
                                selectedKind = maker.id
                            }
                        }
                    }
                }
                .frame(maxHeight: 160)
                .scrollBounceBehavior(.basedOnSize)
                Rule()
            }

            AgentSheetField(
                label: Copy.Agents.accountLabelField,
                placeholder: Copy.Agents.accountLabelPlaceholder,
                text: $label
            )
            .padding(.top, 16)

            if let problem {
                ProblemLine(text: problem) { self.problem = nil }
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agents.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(isSaving ? Copy.Agents.addingAccount : Copy.Agents.add) { save() }
                    .buttonStyle(.macPill())
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .disabled(isSaving)
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func save() {
        problem = nil
        isSaving = true
        Task {
            let error = await app.addAccount(kind: selectedKind, label: label)
            isSaving = false
            if let error {
                problem = error
            } else {
                dismiss()
            }
        }
    }
}

private struct AddACPSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    @State private var name = ""
    @State private var command = ""
    @State private var argsText = ""
    @State private var problem: String?
    @State private var isSaving = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Agents.addACP)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Agents.acpProbeNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            AgentSheetField(
                label: Copy.Agents.acpNameField,
                placeholder: Copy.Agents.acpNameField,
                text: $name
            )
            .padding(.top, 16)

            AgentSheetField(
                label: Copy.Agents.acpCommandField,
                placeholder: "/opt/homebrew/bin/agent",
                text: $command,
                isMono: true
            )
            .padding(.top, 12)

            AgentSheetField(
                label: Copy.Agents.acpArgsField,
                placeholder: Copy.Agents.acpArgsPlaceholder,
                text: $argsText,
                isMono: true
            )
            .padding(.top, 12)

            if let problem {
                ProblemLine(text: problem) { self.problem = nil }
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agents.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(isSaving ? Copy.Agents.addingACP : Copy.Agents.add) { save() }
                    .buttonStyle(.macPill())
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .disabled(isSaving)
        .padding(26)
        .frame(width: 460, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func save() {
        problem = nil
        isSaving = true
        Task {
            let error = await app.addACP(name: name, command: command, argsText: argsText)
            isSaving = false
            if let error {
                problem = error
            } else {
                dismiss()
            }
        }
    }
}

private struct EndpointSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let existing: AgentInfo?

    @State private var name: String
    @State private var endpointProtocol: AgentInfo.EndpointProtocol
    @State private var baseURL: String
    @State private var defaultModel: String
    @State private var extraModelsText: String
    @State private var apiKey = ""
    @State private var clearKey = false
    @State private var problem: String?
    @State private var isSaving = false

    init(existing: AgentInfo?) {
        self.existing = existing
        _name = State(initialValue: existing?.name ?? "")
        _endpointProtocol = State(initialValue: existing?.endpointProtocol ?? .openai)
        _baseURL = State(initialValue: existing?.baseURL ?? "")
        _defaultModel = State(initialValue: existing?.defaultModel == Worker.anyModel ? "" : (existing?.defaultModel ?? ""))
        let extras = existing.map { agent in
            agent.models.map(\.id).filter { $0 != agent.defaultModel }.joined(separator: "\n")
        } ?? ""
        _extraModelsText = State(initialValue: extras)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Text(existing == nil ? Copy.Agents.addEndpoint : Copy.Agents.editEndpointHeading)
                    .type(.macTitle)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Text(Copy.Agents.endpointKeyNote)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 8)

                AgentSheetField(
                    label: Copy.Agents.endpointNameField,
                    placeholder: Copy.Agents.endpointNamePlaceholder,
                    text: $name
                )
                .padding(.top, 16)

                MacLabel(Copy.Agents.endpointProtocolField)
                    .padding(.top, 14)
                    .padding(.bottom, 6)
                SegmentRow(
                    label: Copy.Agents.endpointProtocolField,
                    options: [AgentInfo.EndpointProtocol.openai, .anthropic],
                    selection: $endpointProtocol,
                    minHeight: 30
                ) { $0.displayName }

                AgentSheetField(
                    label: Copy.Agents.endpointURLField,
                    placeholder: Copy.Agents.endpointURLPlaceholder,
                    text: $baseURL,
                    isMono: true
                )
                .padding(.top, 14)

                AgentSheetField(
                    label: Copy.Agents.endpointModelField,
                    placeholder: Copy.Agents.endpointModelPlaceholder,
                    text: $defaultModel,
                    isMono: true
                )
                .padding(.top, 12)

                VStack(alignment: .leading, spacing: 6) {
                    MacLabel(Copy.Agents.endpointExtraModelsField)
                    TextEditor(text: $extraModelsText)
                        .font(TypeStyle.macMono.font)
                        .foregroundStyle(HG.ink)
                        .scrollContentBackground(.hidden)
                        .padding(8)
                        .frame(minHeight: 68, maxHeight: 110)
                        .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                        .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                        .accessibilityLabel(Copy.Agents.endpointExtraModelsField)
                }
                .padding(.top, 12)

                VStack(alignment: .leading, spacing: 6) {
                    MacLabel(Copy.Agents.endpointKeyField)
                    SecureField(
                        "",
                        text: $apiKey,
                        prompt: Text(existing == nil ? Copy.Agents.endpointKeyNewPlaceholder : Copy.Agents.endpointKeyKeepPlaceholder)
                            .foregroundStyle(HG.dim)
                    )
                    .textFieldStyle(.plain)
                    .type(.macMono)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .frame(height: 36)
                    .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                    .disabled(clearKey)
                    .accessibilityLabel(Copy.Agents.endpointKeyField)
                }
                .padding(.top, 14)

                if existing != nil {
                    Toggle(isOn: $clearKey) {
                        MacRowText(title: Copy.Agents.endpointClearKey)
                    }
                    .toggleStyle(MacSwitchStyle())
                    .onChange(of: clearKey) { _, removing in
                        if removing { apiKey = "" }
                    }
                    .padding(.top, 10)
                }

                if let problem {
                    ProblemLine(text: problem) { self.problem = nil }
                        .padding(.top, 12)
                }

                HStack(spacing: 10) {
                    Spacer()
                    Button(Copy.Agents.cancel) { dismiss() }
                        .buttonStyle(.macPill(isFilled: false))
                        .keyboardShortcut(.cancelAction)
                    Button(isSaving ? Copy.Agents.saving : (existing == nil ? Copy.Agents.add : Copy.Agents.save)) { save() }
                        .buttonStyle(.macPill())
                        .keyboardShortcut(.defaultAction)
                }
                .padding(.top, 22)
            }
            .padding(26)
        }
        .scrollBounceBehavior(.basedOnSize)
        .disabled(isSaving)
        .frame(width: 480)
        .frame(maxHeight: 540)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func save() {
        problem = nil
        isSaving = true
        Task {
            let error: String?
            if let existing {
                switch UpdateEndpointRequest.make(
                    name: name,
                    endpointProtocol: endpointProtocol,
                    baseURL: baseURL,
                    defaultModel: defaultModel,
                    extraModelsText: extraModelsText,
                    apiKey: apiKey,
                    clearKey: clearKey
                ) {
                case let .success(request): error = await app.updateEndpoint(id: existing.id, request)
                case let .failure(validation): error = validation.message
                }
            } else {
                switch AddEndpointRequest.make(
                    name: name,
                    endpointProtocol: endpointProtocol,
                    baseURL: baseURL,
                    defaultModel: defaultModel,
                    extraModelsText: extraModelsText,
                    apiKey: apiKey
                ) {
                case let .success(request): error = await app.addEndpoint(request)
                case let .failure(validation): error = validation.message
                }
            }
            isSaving = false
            if let error {
                problem = error
            } else {
                dismiss()
            }
        }
    }
}

private struct AgentSheetField: View {
    let label: String
    let placeholder: String
    @Binding var text: String
    var isMono = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MacLabel(label)
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(isMono ? .macMono : .macBody)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .frame(height: 36)
                .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                .accessibilityLabel(label)
        }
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
            if !app.isOldHelper {
                MacLabel(Copy.Screen.labelPhones).padding(.top, 24).padding(.bottom, 6)
            }
            if let settings = app.settings {
                SwitchRow(
                    title: Copy.Screen.labelReachThisMacFromAnywhere,
                    note: Copy.Screen.labelUsesAnEndToEndEncryptedRelay,
                    isOn: Binding(get: { settings.relayEnabled }, set: { on in Task { await app.change(HelperSettingsChange(relayEnabled: on)) } })
                )
                if settings.relayEnabled {
                    RelayLine(isConnected: settings.relayConnected)
                }
            } else if app.isOldHelper {
                Text(Copy.Screen.labelHypergravityOnYourMacIsAnOlder)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 16)
            }
            if let client = app.client {
                SupportReportButton(client: client).padding(.vertical, 12)
            }
            if app.phones.contains(where: { $0.kind == .phone && $0.hasFullRights }) {
                RemoteReach(includeRelay: false)
                Text(ScreenWords.verifyRemote).type(.macNote).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true).padding(.bottom, 8)
            }
            PhonesRow()
            if let problem = app.phoneTerminalProblem {
                ProblemLine(text: problem) { app.dismissPhoneTerminalProblem() }.padding(.top, 12)
            }
            if let problem = app.problem { ProblemLine(text: problem) { app.problem = nil }.padding(.top, 16) }
        }
        .onAppear {
            app.refresh(all: true)
            Task { await app.lookForPhones() }
        }
        .onChange(of: app.isConnected) { wasConnected, nowConnected in
            if !wasConnected && nowConnected {
                Task { await app.lookForPhones() }
            }
        }
    }

    @ViewBuilder
    private var helper: some View {
        if let notice = HelperNotice(app.supervisor.state) {
            NoticeView(notice: notice)
        } else {
            HStack(spacing: 12) {
                switch app.supervisor.state {
                case let .running(running) where running.owner == .app:
                    MacRowText(title: Copy.Screen.labelRunningInThisApp, note: Copy.Screen.labelPortStopsWhenYouQuit("\(running.port)"))
                case let .running(running):
                    MacRowText(
                        title: Copy.Screen.labelRunningOutsideThisApp,
                        note: Copy.Screen.labelHypergravityWasAlreadyRunningOnPortPossibly("\(running.version)", "\(running.port)"),
                        noteLines: nil
                    )
                default:
                    MacRowText(title: Copy.Screen.labelStarting, note: Copy.Screen.labelOneMoment)
                }
                Button(Copy.Screen.labelShowLog) { Outside.showInFinder(app.supervisor.files.log.path) }.buttonStyle(.macQuiet())
            }
        }
    }
}

private struct PhonesRow: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let phone = app.phones.first(where: \.connected)
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                MacRowText(title: phone == nil ? Copy.Screen.labelNoPhoneConnected : Copy.Screen.labelPhoneConnected, note: app.phones.isEmpty ? phone?.place : nil)
                Button(Copy.Screen.labelPairAPhone) { Desk.shared.openPairing() }.buttonStyle(.macPill(isFilled: false, height: 28))
            }
            .frame(minHeight: 50)
            .overlay(alignment: .top) { Rule() }

            ForEach(app.phones) { paired in
                PairedPhoneRow(phone: paired)
            }
            if !app.phones.isEmpty {
                Rule()
            }
            if app.phones.count > 1 {
                Button(Copy.Screen.labelDisconnectAllDevices) { Task { await app.endAllPairings() } }
                    .buttonStyle(.macQuiet(HG.muted, .macRow, height: 36))
                    .disabled(!app.isConnected || app.isOldHelper)
                    .help(app.isOldHelper ? Copy.Screen.labelHypergravityOnYourMacIsAnOlder2 : "")
                    .padding(.top, 6)
            }
        }
    }
}

private struct PairedPhoneRow: View {
    @Environment(AppModel.self) private var app

    let phone: PairedPhone

    var body: some View {
        let isBusy = app.updatingPhoneTerminalIDs.contains(phone.id)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                MacRowText(title: phone.name, note: phone.statusNote, isStrong: true, noteLines: nil)
                Button(Copy.Sure.device) { Task { await app.remove(phone) } }
                    .buttonStyle(.macQuiet(HG.muted, .macNote, height: 28))
                    .disabled(!app.isConnected || app.isOldHelper)
                    .accessibilityLabel(Copy.Phrase.allowPhone(Copy.Sure.device, phone.name))
            }
            Toggle(
                isOn: Binding(
                    get: { phone.allowTerminal },
                    set: { next in
                        Task { await app.setPhoneTerminal(id: phone.id, allowed: next) }
                    }
                )
            ) {
                MacRowText(title: Copy.Terminal.allowPhone, note: phone.terminalNote, noteLines: nil)
            }
            .toggleStyle(MacSwitchStyle())
            .disabled(app.isOldHelper || !phone.canToggleTerminal || isBusy)
            .accessibilityLabel(Copy.Phrase.allowPhone("\(Copy.Terminal.allowPhone)", "\(phone.name)"))
            if phone.kind == .phone, phone.hasFullRights, !app.isOldHelper { ScreenSetting(device: phone.id).id(phone.id) }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }
}

// MARK: - Keyboard

/// Every key the app knows, from the same list as the menus, with conditional rebinding.
private struct KeyboardPage: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var filter = ""
    @State private var editingCommand: AppCommand?
    @State private var selectedContext: KeyContext = .everywhere
    @State private var pendingCombo: KeyCombo?
    @State private var pendingClash: (message: String, command: AppCommand, combo: KeyCombo?, context: KeyContext)?
    @State private var editorProblem: String?
    @State private var pageProblem: String?
    @State private var isListening = false
    @State private var monitor: Any?
    @State private var showsResetConfirm = false

    private var keymap: KeymapStore { KeymapStore.shared }

    var body: some View {
        let groups = keymap.filteredCommands(query: filter)
        let extras = filteredExtras
        PageScroll {
            controls
                .padding(.bottom, 12)
            if let error = pageProblem ?? keymap.lastError {
                ProblemLine(text: error) {
                    if pageProblem != nil {
                        pageProblem = nil
                    } else {
                        keymap.clearError()
                    }
                }
                .padding(.bottom, 14)
            }

            if groups.isEmpty && extras.isEmpty {
                Text(Copy.MovingIn.noMatchingCommands)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                Rule()
            } else {
                ForEach(groups, id: \.group.id) { entry in
                    commandGroup(entry.group, commands: entry.commands)
                        .padding(.top, entry.group == groups.first?.group ? 4 : 22)
                }
                if !extras.isEmpty {
                    extrasGroup(extras)
                        .padding(.top, groups.isEmpty ? 4 : 22)
                }
                Rule()
            }

            Text(verbatim: Copy.MovingIn.portableFile(PathWords.short(keymap.fileURL.path)))
                .type(.macMonoSmall)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
                .truncationMode(.middle)
                .help(keymap.fileURL.path)
                .padding(.top, 14)
        }
        .onDisappear { stopListening() }
        .sheet(isPresented: $showsResetConfirm) {
            SureLocal(Sure(title: Copy.MovingIn.resetConfirmTitle, action: Copy.MovingIn.resetShortcut,
                           facts: [Copy.MovingIn.resetConfirmNote], undo: Copy.Sure.undo,
                           reversible: false, destructive: true)) {
                stopListening()
                editingCommand = nil
                pendingClash = nil
                editorProblem = nil
                pageProblem = nil
                _ = keymap.resetAll()
            }
        }
    }

    private var controls: some View {
        let field = TextField("", text: $filter, prompt: Text(Copy.MovingIn.filterCommands).foregroundStyle(HG.dim))
            .textFieldStyle(.plain)
            .type(.macRow)
            .foregroundStyle(HG.ink)
            .autocorrectionDisabled()
            .padding(.horizontal, 12)
            .frame(minHeight: 34)
            .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
            .accessibilityLabel(Copy.MovingIn.filterCommands)

        // Resetting, exporting and importing are rare: one menu beside the field.
        return HStack(spacing: 8) {
            field
            MoreMenu(label: Copy.Places.moreActions) {
                Button(Copy.MovingIn.exportShortcuts, sign: .share) { exportKeymap() }
                Button(Copy.MovingIn.importShortcuts, sign: .download) { importKeymap() }
                Divider()
                Button(Copy.MovingIn.resetAllShortcuts, sign: .undo) {
                    stopListening()
                    showsResetConfirm = true
                }
                .disabled(keymap.overrides.isEmpty)
            }
        }
    }

    private func commandGroup(_ group: AppCommand.Group, commands: [AppCommand]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(group.title).padding(.bottom, 6)
            ForEach(commands) { command in
                commandRow(command)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private var filteredExtras: [(title: String, keys: String)] {
        var all: [(title: String, keys: String)] = [
            (Copy.Screen.labelOpenSessionsTo, Copy.Screen.labelTo),
            (Copy.Screen.labelUndoLastListChange, "⌘Z"), // words: draft
            (Copy.Screen.labelNewLine, "⌥Return"),
            (Copy.Screen.labelClosePanel, "Esc"),
            (Copy.Screen.labelChanges + " · " + Copy.Changes.find, "⌘F"),
            (Copy.Screen.labelChanges + " · " + Copy.Changes.fine, "F"),
            (Copy.Screen.nextChange, "J / ]"),
            (Copy.Screen.previousChange, "K / ["),
        ]
        for binding in keymap.reservedDefaults {
            guard let key = binding.displayText else { continue }
            switch binding.command {
            case "whyLine": all.append((Copy.WhyLine.menuItem, key))
            default: break
            }
        }
        if app.preferences.hasSlingshot { all.append((Copy.Slingshot.name, app.preferences.slingshotKey.text)) }
        if app.preferences.hasQuickQuestion {
            all.append((Copy.Screen.labelQuickQuestion, app.preferences.quickQuestionKey.text))
        }
        let words = filter.split(whereSeparator: \.isWhitespace)
        guard !words.isEmpty else { return all }
        return all.filter { extra in
            let text = extra.title + " " + extra.keys
            return words.allSatisfy { text.localizedStandardContains($0) }
        }
    }

    private func extrasGroup(_ extras: [(title: String, keys: String)]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.MovingIn.fixedHeading)
                .padding(.bottom, 6)
            ForEach(Array(extras.enumerated()), id: \.offset) { _, extra in
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text(extra.title)
                        .type(.macNote)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(verbatim: extra.keys)
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                }
                .padding(.vertical, 7)
                .overlay(alignment: .top) { Rule() }
                .accessibilityElement(children: .combine)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private func commandRow(_ command: AppCommand) -> some View {
        let binding = keymap.binding(for: command)
        let isCustom = keymap.isCustom(command)
        let isEditing = editingCommand == command
        let keyLabel = binding.displayText ?? Copy.MovingIn.unbound

        return VStack(alignment: .leading, spacing: 8) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    MacRowText(title: command.title, note: note(for: command), isStrong: isCustom, noteLines: nil)
                    rowBindingDetails(keyLabel: keyLabel, context: binding.when, isCustom: isCustom, isUnbound: binding.isUnbound)
                    rowButtons(command: command, isCustom: isCustom, isEditing: isEditing)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    MacRowText(title: command.title, note: note(for: command), isStrong: isCustom, noteLines: 2)
                    rowBindingDetails(keyLabel: keyLabel, context: binding.when, isCustom: isCustom, isUnbound: binding.isUnbound)
                    rowButtons(command: command, isCustom: isCustom, isEditing: isEditing)
                }
            }

            if isEditing {
                commandEditor(command, binding: binding)
                    .padding(.bottom, 4)
            }
        }
        .padding(.vertical, 8)
        .overlay(alignment: .top) { Rule() }
    }

    /// Nothing where the explanation only says the name again.
    private func note(for command: AppCommand) -> String? {
        AppCommand.restates(command.explanation, command.title) ? nil : command.explanation
    }

    private func rowBindingDetails(keyLabel: String, context: KeyContext, isCustom: Bool, isUnbound: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(verbatim: keyLabel)
                .type(.macMonoSmall)
                .foregroundStyle(isUnbound ? HG.dim : (isCustom ? HG.ink : HG.muted))
                .fixedSize()
            // Everywhere is what a key is unless it says otherwise.
            if context != .everywhere {
                Text(context.displayName)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
        }
    }

    private func rowButtons(command: AppCommand, isCustom: Bool, isEditing: Bool) -> some View {
        HStack(spacing: 10) {
            Button(isEditing ? Copy.MovingIn.cancel : Copy.MovingIn.changeShortcut) {
                if isEditing {
                    closeEditor()
                } else {
                    openEditor(for: command)
                }
            }
            .buttonStyle(.macQuiet(isEditing ? HG.muted : HG.accentText, .macNote))
            .fixedSize()

            if isCustom {
                Button(Copy.MovingIn.resetShortcut) {
                    stopListening()
                    let original = keymap.defaultBinding(for: command)
                    applyResult(
                        keymap.reset(command),
                        command: command,
                        combo: original.combo,
                        context: original.when,
                        openOnClash: true
                    )
                }
                .buttonStyle(.macQuiet(HG.muted, .macNote))
                .fixedSize()
            }
        }
    }

    private func commandEditor(_ command: AppCommand, binding: KeyBinding) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            MacLabel(Copy.MovingIn.contextLabel)
            FlowRow(spacing: 14, lineSpacing: 6) {
                ForEach(KeyContext.allCases, id: \.self) { context in
                    Button {
                        selectContext(context)
                    } label: {
                        HStack(spacing: 6) {
                            ChoiceMark(isOn: selectedContext == context, size: 12)
                            Text(context.displayName)
                                .type(selectedContext == context ? .macRowStrong : .macNote)
                                .foregroundStyle(selectedContext == context ? HG.ink : HG.muted)
                        }
                    }
                    .buttonStyle(.row)
                    .accessibilityAddTraits(selectedContext == context ? [.isButton, .isSelected] : .isButton)
                }
            }

            FlowRow(spacing: 10, lineSpacing: 6) {
                Button(isListening ? Copy.MovingIn.pressShortcut : (binding.displayText ?? Copy.MovingIn.pressShortcut)) {
                    if isListening {
                        stopListening()
                    } else {
                        startListening(for: command)
                    }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .accessibilityLabel(command.title)
                .accessibilityValue(isListening ? Copy.MovingIn.pressShortcut : (binding.displayText ?? Copy.MovingIn.unbound))

                if selectedContext != binding.when, let combo = binding.combo {
                    Button(Copy.MovingIn.save) {
                        stopListening()
                        applyResult(
                            keymap.attemptRebind(command, to: combo, in: selectedContext, replaceConflicts: false),
                            command: command,
                            combo: combo,
                            context: selectedContext,
                            openOnClash: true
                        )
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                }

                Button(Copy.MovingIn.clearShortcut) {
                    stopListening()
                    applyResult(
                        keymap.attemptRebind(command, to: nil, in: selectedContext, replaceConflicts: false),
                        command: command,
                        combo: nil,
                        context: selectedContext,
                        openOnClash: false
                    )
                }
                .buttonStyle(.macQuiet(HG.muted, .macNote))
            }

            if let clash = pendingClash, clash.command == command {
                VStack(alignment: .leading, spacing: 8) {
                    Text(clash.message)
                        .type(.macNote)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 12) {
                        Button(Copy.MovingIn.replace) {
                            applyResult(
                                keymap.attemptRebind(command, to: clash.combo, in: clash.context, replaceConflicts: true),
                                command: command,
                                combo: clash.combo,
                                context: clash.context,
                                openOnClash: false
                            )
                        }
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                        Button(Copy.MovingIn.cancel) {
                            pendingClash = nil
                            pendingCombo = nil
                            selectedContext = keymap.binding(for: command).when
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote))
                    }
                }
            } else if let editorProblem {
                ProblemLine(text: editorProblem) { self.editorProblem = nil }
            }
        }
        .padding(.top, 8)
        .padding(.leading, 12)
        .overlay(alignment: .top) { Rule().padding(.leading, 12) }
    }

    private func openEditor(for command: AppCommand) {
        stopListening()
        editingCommand = command
        selectedContext = keymap.binding(for: command).when
        pendingCombo = nil
        pendingClash = nil
        editorProblem = nil
        pageProblem = nil
    }

    private func closeEditor() {
        stopListening()
        editingCommand = nil
        pendingCombo = nil
        pendingClash = nil
        editorProblem = nil
    }

    private func selectContext(_ context: KeyContext) {
        // Keep context edits as draft state until the user records a shortcut or clicks Save.
        selectedContext = context
        pendingCombo = nil
        pendingClash = nil
        editorProblem = nil
    }

    private func startListening(for command: AppCommand) {
        stopListening()
        editorProblem = nil
        pendingClash = nil
        isListening = true
        keymap.isRecordingShortcut = true
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            guard let combo = KeymapStore.keyCombo(from: event) else { return nil }
            MainActor.assumeIsolated {
                if combo.key == "escape" {
                    stopListening()
                    return
                }
                pendingCombo = combo
                let result = keymap.attemptRebind(command, to: combo, in: selectedContext, replaceConflicts: false)
                stopListening()
                applyResult(result, command: command, combo: combo, context: selectedContext, openOnClash: true)
            }
            return nil
        }
    }

    private func stopListening() {
        if let monitor {
            NSEvent.removeMonitor(monitor)
        }
        monitor = nil
        isListening = false
        keymap.isRecordingShortcut = false
    }

    private func applyResult(
        _ result: KeymapStore.RebindResult,
        command: AppCommand,
        combo: KeyCombo?,
        context: KeyContext,
        openOnClash: Bool,
        keepOpen: Bool = false
    ) {
        switch result {
        case .applied:
            pendingClash = nil
            pendingCombo = nil
            editorProblem = nil
            pageProblem = nil
            if !keepOpen {
                closeEditor()
            }
        case let .clash(issues, _):
            stopListening()
            if openOnClash {
                editingCommand = command
                selectedContext = context
                pendingCombo = combo
            }
            editorProblem = nil
            pendingClash = (keymap.clashMessage(for: issues), command, combo, context)
        case let .rejected(issue):
            pendingClash = nil
            pendingCombo = nil
            editorProblem = keymap.issueMessage(for: issue)
        case let .saveFailed(message):
            pendingClash = nil
            pendingCombo = nil
            editorProblem = message
        }
    }

    private func exportKeymap() {
        stopListening()
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "keybindings.json"
        panel.begin { response in
            let url = response == .OK ? panel.url : nil
            guard let url else { return }
            MainActor.assumeIsolated {
                do {
                    try keymap.exportTo(url: url)
                    pageProblem = nil
                } catch {
                    pageProblem = Copy.MovingIn.keybindingsSaveFailed
                }
            }
        }
    }

    private func importKeymap() {
        stopListening()
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.begin { response in
            let url = response == .OK ? panel.url : nil
            guard let url else { return }
            MainActor.assumeIsolated {
                switch keymap.importFrom(url: url) {
                case .imported:
                    closeEditor()
                    pageProblem = nil
                case let .rejected(message):
                    pageProblem = message
                }
            }
        }
    }
}
