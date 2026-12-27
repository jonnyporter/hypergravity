import SwiftUI
import UIKit

/// How the phone reaches the Mac, and everything about this pairing.
struct ConnectionScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var milliseconds: Int?
    @AppStorage(NextPrompt.key) private var suggests = true
    @State private var showsWidgets = false
    @State private var showTitlesLocked = GlanceSnapshotStore().showTitlesLocked

    private var config: ConnectionConfig? { appState.connectionConfig }
    private var route: ActiveRoute { config?.activeRoute ?? .lan }
    private var isOffline: Bool {
        MovingInPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        )
    }

    @ViewBuilder
    private func license(_ name: String, _ title: String) -> some View {
        if let file = Bundle.main.url(forResource: name, withExtension: "txt"), let notice = try? String(contentsOf: file, encoding: .utf8) {
            DisclosureGroup(title) {
                Text(verbatim: notice).font(.footnote).textSelection(.enabled)
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelConnection)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    ConnectionLine(
                        mac: MacWords.kind(config?.macName ?? ""),
                        words: lineWords(unit: "ms"),
                        spoken: lineWords(unit: milliseconds == 1 ? "millisecond" : "milliseconds"),
                        isConnected: appState.isConnected
                    )
                    .padding(.top, 8)
                    .padding(.bottom, 18)
                    routes
                    SectionLabel(Copy.Screen.labelThisPairing).padding(.top, 20).padding(.bottom, 8)
                    link(config?.macName ?? Copy.Screen.labelYourMac, pairedText, to: .pairAgain)
                    if let identity = appState.deviceIdentity {
                        LinkRowLabel(
                            title: Copy.Places.thisDeviceHeading,
                            note: "\(identity.rights.label). \(Copy.Places.changeRightsOnMac)",
                            minHeight: 62,
                            hasArrow: false
                        )
                        .accessibilityElement(children: .combine)
                    }
                    link(Copy.Screen.labelAddressAndKeys, address, to: .byHand)
                    link(NotificationCopy.title, notificationsNote, to: .notifications)
                    link(Copy.PhoneLocal.screenTitle, phoneLocalNote, to: .phoneEndpoints)
                    Button { showsWidgets = true } label: {
                        LinkRowLabel(title: GlanceCopy.privacyHeading, note: widgetsNote)
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(.isButton)
                    SectionLabel(Copy.Screen.labelGeneral).padding(.top, 20).padding(.bottom, 8)
                    Text(Copy.Freely.startsIn).type(.row).foregroundStyle(HG.ink)
                    ReachPicker(mode: appState.startMode, bypassModes: appState.offersBypass, label: Copy.Freely.startsIn) { mode in
                        Task { await appState.setStartMode(mode) }
                    }
                    .padding(.bottom, 14)
                    if let problem = appState.startModeProblem { ProblemText(problem) }
                    Toggle(Copy.Screen.nextPrompt, isOn: $suggests).toggleStyle(.switch)
                    SectionLabel(Copy.MovingIn.preferencesHeading).padding(.top, 20).padding(.bottom, 8)
                    if let voices = MacVoices.shared.now {
                        link(Copy.Voices.title, voices.chosen?.name ?? Copy.Voices.system, to: .voice)
                    }
                    link(Copy.Screen.labelColors, Copy.Screen.labelAccentBlackHoleChangedLines, to: .colors)
                    if AppLanguage.shared.available.count > 1 {
                        link(Copy.Language.title, AppLanguage.shared.selectionName, to: .language)
                    }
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
                }
                .padding(.horizontal, Space.side)
            } bottom: {
                Button { Task { await appState.requestUnpair() } } label: {
                    Text(Copy.Screen.labelUnpairYourMac).frame(maxWidth: .infinity)
                }
                .buttonStyle(.quiet(HG.bad, .body))
            }
        }
        .screen()
        .task(id: "\(route.rawValue) \(appState.isConnected) \(appState.networkGeneration) \(scenePhase == .active)") {
            if scenePhase == .active { await measure() }
        }
        .task { await appState.loadPhoneLocalIfNeeded() }
        .task {
            showTitlesLocked = GlanceSnapshotStore().showTitlesLocked
            await appState.refreshNotificationPermission()
            if appState.isPaired {
                await appState.refreshAgentWidgets()
            }
            await appState.refreshDeviceIdentity()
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
        .fullScreenCover(isPresented: $showsWidgets) {
            GlanceWidgetsScreen(showsPrivacyToggle: true)
                .environmentObject(appState)
        }
    }

    // MARK: Routes

    @ViewBuilder
    private var routes: some View {
        let hasLAN = config?.normalizedLANURL.isEmpty == false
        let hasRelay = config?.hasValidWormhole == true
        RouteRow(
            title: Copy.Screen.labelAtHome, note: Copy.Screen.labelDirectConnectionOnYourWiFi,
            state: state(.lan, isSetUp: hasLAN, isReady: true), isInUse: isInUse(.lan)
        )
        let hasTailscale = config?.normalizedTailscaleURL?.isEmpty == false
        if hasTailscale {
            RouteRow(
                title: "Tailscale", note: Copy.Screen.labelDirectConnectionOnYourPrivateNetwork,
                state: state(.tailscale, isSetUp: true, isReady: true), isInUse: isInUse(.tailscale)
            )
        }
        let macIsOnRelay = appState.serverStatus?.wormholeConnected ?? true
        RouteRow(
            title: Copy.Screen.labelAwayFromHome,
            note: hasRelay && !macIsOnRelay
                ? Copy.Screen.labelMacIsnTConnectedToTheRelay
                : Copy.Screen.labelEndToEndEncryptedThroughTheRelay,
            state: state(.wormhole, isSetUp: hasRelay, isReady: macIsOnRelay), isInUse: isInUse(.wormhole)
        )
        Text(hasRelay
            ? Copy.Relay.ways([hasLAN, hasTailscale, hasRelay].filter { $0 }.count)
            : Copy.Screen.labelToConnectAwayFromHomePairAgain)
            .type(.label)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
    }

    private func isInUse(_ other: ActiveRoute) -> Bool { appState.isConnected && route == other }

    private func state(_ other: ActiveRoute, isSetUp: Bool, isReady: Bool) -> String {
        if !isSetUp { return Copy.Screen.labelNotSetUp }
        if isInUse(other) { return Copy.Screen.labelInUse }
        // Nothing is known about a way that is not in use while the Mac does not answer.
        return appState.isConnected ? (isReady ? Copy.Screen.labelReady : Copy.Screen.labelNotReady) : ""
    }

    private func lineWords(unit: String) -> String {
        guard appState.isConnected else { return appState.connectionIssue == nil ? Copy.Screen.labelConnecting : Copy.Screen.labelNotConnected }
        let way: String
        switch route {
        case .lan: way = Copy.Screen.labelWiFi
        case .tailscale: way = "Tailscale"
        case .wormhole: way = Copy.Screen.labelRelay
        }
        return milliseconds.map { "\(way), \(CountWords.number($0)) \(unit)" } ?? way
    }

    private func measure() async {
        milliseconds = nil
        while !Task.isCancelled, appState.isConnected, let client = appState.apiClient {
            let time = try? await client.roundTrip()
            guard !Task.isCancelled else { return }
            milliseconds = time
            try? await Task.sleep(for: .seconds(10))
        }
    }

    // MARK: Pairing

    private var pairedText: String {
        guard let date = appState.pairedAt else { return Copy.Screen.labelPairAgainWithANewCode }
        let isThisYear = Calendar.current.isDate(date, equalTo: Date(), toGranularity: .year)
        let day = isThisYear ? date.formatted(.dateTime.day().month(.wide).locale(AppLanguage.locale)) : date.formatted(.dateTime.day().month(.wide).year().locale(AppLanguage.locale))
        return Copy.Screen.labelPairedOn("\(day)")
    }

    /// The address without what goes without saying.
    private var address: String {
        let url = [config?.normalizedLANURL, config?.normalizedTailscaleURL].compactMap { $0 }.first { !$0.isEmpty }
        guard let url else { return Copy.Screen.labelRelayOnly }
        return url.hasPrefix("http://") ? String(url.dropFirst(7)) : url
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

    private func link(_ title: String, _ note: String, to route: Route) -> some View {
        Button { navigator.open(route) } label: { LinkRowLabel(title: title, note: note) }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
    }
}

/// The phone, the Mac, and what lies between them.
private struct ConnectionLine: View {
    let mac: String
    let words: String
    let spoken: String
    let isConnected: Bool

    var body: some View {
        VStack(spacing: 14) {
            ZStack {
                Line()
                    .stroke(isConnected ? HG.accent : HG.dim, style: StrokeStyle(lineWidth: 2, dash: isConnected ? [] : [4, 6]))
                    .frame(height: 2)
                    .padding(.horizontal, 28)
                HStack {
                    Circle()
                        .strokeBorder(HG.ink, lineWidth: 2)
                        .background(Circle().fill(HG.background))
                        .frame(width: 56, height: 56)
                    Spacer()
                    Group {
                        if isConnected {
                            BlackHoleView(state: .idle, size: 56, framing: .ring)
                        } else {
                            QuietHole(size: 56)
                        }
                    }
                    .background(Circle().fill(HG.background))
                }
                Text(words)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 64)
                    .alignmentGuide(VerticalAlignment.center) { $0[.bottom] + 8 }
            }
            HStack {
                Text(UIDevice.current.userInterfaceIdiom == .pad ? Copy.Summary.iPad : Copy.Summary.iPhone)
                Spacer()
                Text(mac)
            }
            .type(.small)
            .foregroundStyle(HG.ink)
        }
        .padding(.top, 18)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spoken)
    }

    private struct Line: Shape {
        func path(in rect: CGRect) -> Path {
            Path { path in
                path.move(to: CGPoint(x: rect.minX, y: rect.midY))
                path.addLine(to: CGPoint(x: rect.maxX, y: rect.midY))
            }
        }
    }
}

private struct RouteRow: View {
    let title: String
    let note: String
    let state: String
    let isInUse: Bool

    var body: some View {
        HStack(spacing: 14) {
            RowText(title: title, note: note)
            Text(state)
                .type(.label)
                .foregroundStyle(isInUse ? HG.accentText : HG.muted)
                .fixedSize()
        }
        .padding(.vertical, 8)
        .frame(minHeight: 66)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}
