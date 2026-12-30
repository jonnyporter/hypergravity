import SwiftUI

#if !HG_TESTING
@MainActor
private struct PhonePermissions: PermissionSource {
    let app: AppState
    let device = DevicePermissions { _ in
        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
    }

    func read() async -> AccessReport {
        await device.read()
    }

    func ask(_ item: AccessItem) async {
        await device.ask(item)
        if item == .notifications { await app.refreshNotificationPermission() }
    }
}
#endif

struct PhonePermissionOffer: ViewModifier {
    @EnvironmentObject private var app: AppState
    @EnvironmentObject private var navigator: Navigator
    @AppStorage("OfferedPermissions") private var offered = false
    @State private var showing = false
    @State private var remote: String?
    @State private var testDevice: String?

    private var eligible: String? {
        guard app.isPaired, app.activeComputerIsMac, !app.deviceIdentityUnsupported,
              let device = app.deviceIdentity, device.canPrepareScreen else { return nil }
        return device.id
    }

    func body(content: Content) -> some View {
        content
            .onChange(of: app.isPaired, initial: true) { _, paired in
                guard paired else { showing = false; return }
                #if !HG_TESTING
                guard !offered else { return }
                showing = true
                #endif
            }
            .onChange(of: eligible, initial: true) { _, device in
                #if !HG_TESTING
                if remote != device { remote = nil }
                guard let device, !UserDefaults.standard.bool(forKey: "RemoteSetup.\(device)") else { return }
                remote = device
                showing = true
                #endif
            }
            .sheet(isPresented: $showing, onDismiss: {
                if let device = remote { UserDefaults.standard.set(true, forKey: "RemoteSetup.\(device)") }
                remote = nil
                if let testDevice, testDevice == eligible { navigator.open(.macCheck) }
                testDevice = nil
                offered = true
            }) {
                if let device = remote, device == eligible {
                    PhoneScreenSetup(app: app, device: device, reviewed: offered) { test in
                        UserDefaults.standard.set(true, forKey: "RemoteSetup.\(device)")
                        if test { testDevice = device }
                        if test || offered { showing = false } else { remote = nil }
                    }
                    .id(device)
                } else {
                    PhonePermissionSheet(app: app, review: false, interacted: { offered = true })
                }
            }
    }
}

/// Register only the public key. This cannot grant access, view the desktop or start a stream.
private struct PhoneScreenSetup: View {
    @ObservedObject var app: AppState
    let device: String
    let reviewed: Bool
    let finish: (Bool) -> Void
    @Environment(\.scenePhase) private var phase
    @State private var facts: MacFacts?
    @State private var problem: String?
    @State private var refresh = 0

    var body: some View {
        VStack(spacing: 16) {
            ScrollView {
                VStack(spacing: 18) {
                    IconView(.mac, size: 50, color: HG.accent).accessibilityHidden(true)
                    Text(ScreenWords.remote).type(.title).accessibilityAddTraits(.isHeader)
                    Text(app.activeComputerTitle).type(.rowStrong)
                    Text(ScreenWords.phoneIntro).type(.body).foregroundStyle(HG.muted)
                    Rule()
                    Text(status).type(.body)
                        .foregroundStyle(problem == nil ? HG.ink : HG.bad)
                        .accessibilityIdentifier("remote.setup.status")
                }
                .frame(maxWidth: .infinity)
                .multilineTextAlignment(.center)
                .padding(.top, 46)
            }
            if facts?.canSee == true {
                Button(ScreenWords.phoneTest) { finish(true) }.buttonStyle(.pill())
            } else if problem != nil {
                Button(ScreenWords.retry) { refresh += 1 }.buttonStyle(.pill())
            }
            Button(reviewed ? (facts?.canSee == true ? Copy.Screen.labelDone : Copy.Screen.labelNotNow)
                            : ScreenWords.phoneNext) { finish(false) }
                .buttonStyle(.pill(.outlined))
        }
        .padding(.horizontal, Space.side).padding(.bottom, 20)
        .background(HG.background).foregroundStyle(HG.ink)
        .task(id: "\(phase == .active)-\(app.networkGeneration)-\(app.isConnected)-\(refresh)") {
            facts = nil
            problem = nil
            guard phase == .active else { return }
            guard app.isConnected, let client = app.apiClient else { problem = ScreenWords.offline; return }
            var offered = false
            while !Task.isCancelled, client === app.apiClient, app.deviceIdentity?.id == device,
                  app.deviceIdentity?.canPrepareScreen == true {
                do {
                    let next = try await client.checkMac()
                    guard !Task.isCancelled, app.apiClient === client, app.deviceIdentity?.id == device,
                          app.deviceIdentity?.canPrepareScreen == true else { return }
                    if !offered && next.canPrepare && next.prepared == false {
                        offered = true
                        try await app.registerScreen(device: device, client: client)
                        continue
                    }
                    facts = next
                } catch {
                    guard !Task.isCancelled, app.apiClient === client else { return }
                    switch (error as? APIError)?.statusCode {
                    case 403: problem = ScreenWords.denied
                    case 404: problem = ScreenWords.update
                    default: problem = offered ? ScreenWords.phoneFailed : ScreenWords.offline
                    }
                    return
                }
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    private var status: String {
        if let problem { return problem }
        guard let facts else { return ScreenWords.checking }
        if facts.locked != false { return facts.lockLine }
        if let hint = facts.hint { return hint }
        if facts.canControl { return ScreenWords.phoneReady }
        return facts.canSee ? ScreenWords.viewOnly : ScreenWords.unavailable
    }
}

struct PhonePermissionSheet: View {
    @ObservedObject var app: AppState
    let review: Bool
    let interacted: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var guide: PermissionGuide
    @State private var report = AccessReport()

    init(app: AppState, review: Bool, interacted: @escaping () -> Void = {}) {
        self.app = app
        self.review = review
        self.interacted = interacted
        #if HG_TESTING
        _guide = State(initialValue: PermissionGuide(SamplePermissions(phone: true)))
        #else
        _guide = State(initialValue: PermissionGuide(PhonePermissions(app: app)))
        #endif
    }

    var body: some View {
        PermissionSheet(guide: guide, mac: report, interacted: interacted, review: review) { dismiss() }
            .task { await guide.refresh() }
            .task(id: "\(app.networkGeneration)-\(app.activeComputerIsMac)-\(review || guide.remaining.isEmpty)") {
                guard app.activeComputerIsMac, review || guide.remaining.isEmpty else { report = AccessReport(); return }
                let next = try? await app.apiClient?.macPermissions()
                if !Task.isCancelled { report = next ?? AccessReport() }
            }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
                Task { await guide.refresh() }
            }
    }
}

/// Can also stand on its own in Mac check.
struct MacPermissionCheck: View {
    @EnvironmentObject private var app: AppState
    @Environment(\.scenePhase) private var phase
    @State private var report = AccessReport()

    var body: some View {
        VStack { MacPermissionNote(report: report) }
            .task(id: "\(phase)-\(app.pairingGeneration)-\(app.networkGeneration)-\(app.activeComputerIsMac)") {
                report = AccessReport()
                guard app.activeComputerIsMac else { return }
                while phase == .active && !Task.isCancelled {
                    guard let next = try? await app.apiClient?.macPermissions(), !Task.isCancelled else { return }
                    report = next
                    try? await Task.sleep(for: .seconds(15))
                }
            }
    }
}
