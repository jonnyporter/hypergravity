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
    @AppStorage("OfferedPermissions") private var offered = false
    @State private var showing = false

    func body(content: Content) -> some View {
        content
            .onChange(of: app.isPaired, initial: true) { _, paired in
                guard paired else { showing = false; return }
                #if !HG_TESTING
                guard !offered else { return }
                showing = true
                #endif
            }
            .sheet(isPresented: $showing, onDismiss: { offered = true }) {
                PhonePermissionSheet(app: app, review: false, interacted: { offered = true })
            }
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
