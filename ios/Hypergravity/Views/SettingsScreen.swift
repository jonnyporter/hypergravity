import SwiftUI

/// Everything that can be set, one row each. The gear on the first screen leads here.
struct SettingsScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @AppStorage(NextPrompt.key) private var suggests = true
    @State private var showsWidgets = false
    @State private var showsPermissions = false
    @State private var showsLimits = false
    @State private var showsComputers = false
    @State private var showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
    @State private var apps: ComputerAbout?

    private var isOffline: Bool {
        MovingInPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelSettings)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    link(appState.activeComputerTitle, connectionNote, to: .connection)
                    PhoneSettingsLinks(
                        computer: computerNote,
                        voice: voiceNote,
                        showsComputerApps: appState.activeComputerIsMac
                    ) { page in
                        switch page {
                        case .permissions: showsPermissions = true
                        case .computer: navigator.open(.appsHere)
                        case .voice: navigator.open(.voice)
                        case .colors: navigator.open(.colors)
                        case .limits: showsLimits = true
                        case .places: showsComputers = true
                        }
                    }
                    link(NotificationCopy.title, notificationsNote, to: .notifications)
                    Button { showsWidgets = true } label: {
                        LinkRowLabel(title: GlanceCopy.privacyHeading, note: widgetsNote)
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(.isButton)
                    if AppLanguage.shared.available.count > 1 {
                        link(Copy.Language.title, AppLanguage.shared.selectionName, to: .language)
                    }
                    SectionLabel(Copy.Freely.startsIn).padding(.top, 20).padding(.bottom, 8)
                    ReachPicker(mode: appState.startMode, bypassModes: appState.offersBypass, label: Copy.Freely.startsIn) { mode in
                        Task { await appState.setStartMode(mode) }
                    }
                    .padding(.bottom, 14)
                    if let problem = appState.startModeProblem { ProblemText(problem) }
                    Toggle(isOn: $suggests) { Text(Copy.Screen.nextPrompt).type(.row).foregroundStyle(HG.ink) }
                        .toggleStyle(.switch)
                        .tint(HG.accent)
                        .frame(minHeight: 56)
                        .overlay(alignment: .top) { Rule() }
                    SectionLabel(Copy.Screen.labelGeneral).padding(.top, 20).padding(.bottom, 8)
                    link(Copy.PhoneLocal.screenTitle, phoneLocalNote, to: .phoneEndpoints)
                    if MovingInPhoneEntry.showsTrackersEntry(support: appState.trackersSupport, isOffline: isOffline) {
                        link(
                            Copy.MovingIn.trackersTitle,
                            MovingInPhoneEntry.trackersRowNote(snapshot: appState.trackersSnapshot) ?? "",
                            to: .trackers
                        )
                    }
                    if MovingInPhoneEntry.showsImportsEntry(support: appState.importsSupport, isOffline: isOffline) {
                        link(
                            Copy.MovingIn.importPhoneRowTitle,
                            MovingInPhoneEntry.importsRowNote(snapshot: appState.importsSnapshot) ?? "",
                            to: .imports
                        )
                    }
                    link(Copy.Screen.labelSupportHypergravity, Copy.Screen.labelOneTimeTip, to: .tip)
                    license("ghostty", Copy.Screen.labelGhosttyLicense) // words: draft
                    license("swiftmath", Copy.Screen.labelSwiftmathLicense) // words: draft
                    if !AppVersion.display.isEmpty {
                        Text(Copy.Screen.labelVersion(AppVersion.display))
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .textSelection(.enabled)
                            .padding(.top, 20)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.bottom, 24)
            }
        }
        .screen()
        .task { await appState.loadPhoneLocalIfNeeded() }
        .task(id: "\(appState.isConnected) \(appState.pairingGeneration) \(appState.activeComputerIsMac) \(navigator.path.last == .settings)") {
            guard appState.isConnected, appState.activeComputerIsMac, let client = appState.apiClient else { apps = nil; return }
            let found = try? await client.fetchComputerAbout()
            guard !Task.isCancelled, client === appState.apiClient else { return }
            apps = found
        }
        .task {
            showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            await appState.refreshNotificationPermission()
            if appState.isPaired {
                await appState.refreshAgentWidgets()
            }
            if appState.isConnected {
                async let importsTask: Void = appState.refreshImports()
                async let trackersTask: Void = appState.refreshTrackers()
                _ = await (importsTask, trackersTask)
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
                Task { await appState.refreshNotificationPermission() }
            }
        }
        .onChange(of: showsWidgets) { _, isShowing in
            if !isShowing {
                showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            }
        }
        .sheet(isPresented: $showsLimits) { SettingsLimits() }
        .sheet(isPresented: $showsComputers) { SettingsComputers() }
        .sheet(isPresented: $showsPermissions) {
            PhonePermissionSheet(app: appState, review: true)
        }
        .fullScreenCover(isPresented: $showsWidgets) {
            GlanceWidgetsScreen(showsPrivacyToggle: true)
                .environmentObject(appState)
        }
    }

    private var computerNote: String? {
        guard appState.isConnected, let apps, apps.isThere, let isOn = apps.isOn else { return nil }
        return isOn ? (apps.asks?.now ?? Copy.Computer.nowOn) : Copy.Computer.nowOff
    }

    private var voiceNote: String? {
        guard appState.isConnected, let voices = MacVoices.shared.now else { return nil }
        return voices.readingVoice
    }

    private var connectionNote: String {
        let routeText: String
        if !appState.isConnected {
            routeText = appState.connectionIssue == nil ? Copy.Screen.labelConnecting : Copy.Screen.labelNotConnected
        } else {
            routeText = switch appState.connectionConfig?.activeRoute ?? .lan {
            case .lan: Copy.Screen.labelWiFi
            case .tailscale: "Tailscale"
            case .wormhole: Copy.Screen.labelRelay
            }
        }
        guard appState.pairedComputers.count > 1 else { return routeText }
        return "\(routeText), \(Copy.Pairing.computersCount(appState.pairedComputers.count, AppState.maxPairedComputers))"
    }

    private func link(_ title: String, _ note: String, to route: Route) -> some View {
        Button { navigator.open(route) } label: { LinkRowLabel(title: title, note: note) }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
    }

    @ViewBuilder
    private func license(_ name: String, _ title: String) -> some View {
        if let file = Bundle.main.url(forResource: name, withExtension: "txt"), let notice = try? String(contentsOf: file, encoding: .utf8) {
            DisclosureGroup(title) {
                Text(verbatim: notice).font(.footnote).textSelection(.enabled)
            }
        }
    }

    private var notificationsNote: String {
        if appState.notificationChoice != .off && appState.notificationPermission == .denied {
            return NotificationCopy.osOff
        }
        return NotificationPolicy.title(for: appState.notificationChoice)
    }

    private var widgetsNote: String {
        if !appState.widgetsUnsupported, !appState.agentWidgets.isEmpty {
            return GlanceCopy.customCount(appState.agentWidgets.count)
        }
        return showTitlesLocked
            ? Copy.Screen.labelTitlesShownOnLockScreen // words: draft
            : Copy.Screen.labelTitlesHiddenOnLockScreen // words: draft
    }

    private var phoneLocalNote: String {
        PhoneLocalExtraCopy.addressesSummary(
            count: appState.phoneLocalEndpoints.count,
            usage: appState.phoneLocalDailyUsage
        )
    }
}

private struct SettingsLimits: View {
    @EnvironmentObject private var app: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var loading = true

    var body: some View {
        BottomSheet(title: Copy.Limits.heading) {
            let limits = PlanLimits(agents: app.agents, workers: app.workers?.agents ?? [])
            if !app.isConnected {
                SheetText(Copy.Screen.labelNotConnected)
            } else if !limits.isEmpty {
                PlanLimitsTable(limits: limits, text: .small, note: .label, isNarrow: true).padding(.top, 14)
            } else if loading {
                ProgressView().padding(.top, 14)
            } else {
                SheetText(Copy.Chooser.limitUnknown)
                Button(Copy.Agents.tryAgain) { Task { await load() } }.buttonStyle(.quiet())
            }
            Button(Copy.List.done) { dismiss() }.buttonStyle(.quiet())
        }
        .task(id: app.isConnected ? app.networkGeneration : nil) { await load() }
    }

    private func load() async {
        guard app.isConnected else { return }
        loading = true
        async let agents: Void = app.lookForAgents()
        await app.refreshWorkers()
        await agents
        if !Task.isCancelled { loading = false }
    }
}

private struct SettingsComputers: View {
    @EnvironmentObject private var app: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var selected: PlaceInfo?

    var body: some View {
        BottomSheet(title: Copy.Places.otherComputers) {
            if !app.isConnected && app.remotePlaces.isEmpty {
                SheetText(Copy.Screen.labelNotConnected)
            } else if app.placesSupport == .unsupported {
                SheetText(Copy.Places.olderHelper)
            } else if app.remotePlaces.isEmpty && app.placesProblem == nil {
                if app.isLoadingPlaces {
                    ProgressView().padding(.top, 14)
                } else {
                    SheetText(Copy.Places.addOnMac)
                }
            } else {
                ComputersSection(isOfflineReadOnly: !app.isConnected, showsHeading: false) { selected = $0 }
                    .padding(.top, 12)
            }
            Button(Copy.List.done) { dismiss() }.buttonStyle(.quiet())
        }
        .task(id: app.isConnected ? app.networkGeneration : nil) {
            if app.isConnected { await app.refreshPlaces() }
        }
        .onChange(of: app.pairingGeneration) { _, _ in selected = nil }
        .sheet(item: $selected) { place in
            PlaceDetailSheet(placeID: place.id, initialPlace: place, isOfflineReadOnly: !app.isConnected)
        }
    }
}

/// Work in other apps, for the whole Mac: whether agents may, and how much they ask.
struct AppsHereScreen: View {
    @EnvironmentObject private var appState: AppState

    @State private var about: ComputerAbout?
    @State private var problem: String?
    @State private var isChanging = false

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Computer.switchName)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if !appState.isConnected || appState.apiClient == nil {
                        SheetText(Copy.Screen.labelNotConnected)
                    } else {
                        if let about { page(about) } else if problem == nil { SheetText(Copy.Computer.loading) }
                        if let problem {
                            ProblemText(problem).padding(.top, 14)
                            if problem != Copy.Computer.olderHelper {
                                Button(Copy.Agents.tryAgain) {
                                    Task { await change { try await $0.fetchComputerAbout() } }
                                }
                                .buttonStyle(.quiet()).disabled(isChanging)
                            }
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.bottom, 24)
            }
        }
        .screen()
        .task(id: "\(appState.isConnected) \(appState.pairingGeneration)") {
            about = nil
            problem = nil
            isChanging = false
            await change { try await $0.fetchComputerAbout() }
        }
    }

    @ViewBuilder
    private func page(_ about: ComputerAbout) -> some View {
        if !about.isThere {
            Text(verbatim: about.text).type(.small).foregroundStyle(HG.muted).padding(.top, 8)
        } else {
            let isOn = about.isOn ?? true
            Toggle(isOn: Binding(get: { isOn }, set: { on in Task { await change { try await $0.setComputer(isOn: on) } } })) {
                RowText(title: Copy.Computer.switchName, note: isOn ? Copy.Computer.onHere : Copy.Computer.offHere)
            }
            .toggleStyle(.switch)
            .tint(HG.accent)
            .frame(minHeight: 62)
            .disabled(isChanging)
            if isOn, let asks = about.asks {
                SectionLabel(Copy.Computer.asksHeading).padding(.top, 20).padding(.bottom, 8)
                ForEach(ComputerAsks.allCases) { one in
                    ChoiceRow(title: one.title, note: one.note, isOn: one == asks) {
                        guard one != asks else { return }
                        Task { await change { try await $0.setComputer(asks: one) } }
                    }
                    .disabled(isChanging)
                }
                Text(Copy.Computer.alwaysClosed)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
            if isOn, !about.permissions.isEmpty {
                SectionLabel(Copy.Computer.fromMacOS).padding(.top, 24).padding(.bottom, 8)
                ForEach(about.permissions) { permission in
                    HStack(spacing: 14) {
                        RowText(title: permission.title, note: permission.isGiven ? permission.text : Copy.Computer.atTheMac)
                        Text(permission.isGiven ? Copy.Computer.given : Copy.Computer.notGiven)
                            .type(.label)
                            .foregroundStyle(permission.isGiven ? HG.dim : HG.accentText)
                            .fixedSize()
                    }
                    .padding(.vertical, 8)
                    .frame(minHeight: 62)
                    .overlay(alignment: .top) { Rule() }
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private func change(_ call: (APIClient) async throws -> ComputerAbout?) async {
        guard appState.isConnected, let client = appState.apiClient, !isChanging else { return }
        isChanging = true
        defer { if client === appState.apiClient { isChanging = false } }
        do {
            let found = try await call(client)
            guard client === appState.apiClient, !Task.isCancelled else { return }
            problem = found == nil ? Copy.Computer.olderHelper : nil
            about = found
        } catch is CancellationError {
            return
        } catch {
            guard client === appState.apiClient, !Task.isCancelled else { return }
            problem = error.localizedDescription
        }
    }
}
