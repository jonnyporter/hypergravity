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
    @State private var guide: PermissionGuide?
    @State private var report = AccessReport()

    func body(content: Content) -> some View {
        content
            .onChange(of: app.isPaired, initial: true) { _, paired in
                guard paired else { guide = nil; return }
                #if !HG_TESTING
                guard !offered else { return }
                guide = PermissionGuide(PhonePermissions(app: app))
                #endif
            }
            .sheet(isPresented: Binding(get: { guide != nil }, set: { if !$0 { offered = true; guide = nil } })) {
                if let guide {
                    PermissionSheet(guide: guide, mac: report, interacted: { offered = true }) { self.guide = nil }
                        .task { await guide.refresh() }
                        .task(id: "\(app.networkGeneration)-\(guide.ready && guide.remaining.isEmpty)") {
                            report = (try? await app.apiClient?.macPermissions()) ?? AccessReport()
                        }
                        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
                            Task { await guide.refresh() }
                        }
                }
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
            .task(id: "\(phase)-\(app.pairingGeneration)-\(app.networkGeneration)") {
                report = AccessReport()
                while phase == .active && !Task.isCancelled {
                    guard let next = try? await app.apiClient?.macPermissions(), !Task.isCancelled else { return }
                    report = next
                    try? await Task.sleep(for: .seconds(15))
                }
            }
    }
}
