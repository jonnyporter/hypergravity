import SwiftUI

struct MacPermissionSheet: View {
    @Environment(AppModel.self) private var app
    let guide: PermissionGuide
    let close: () -> Void

    var body: some View {
        PermissionSheet(guide: guide, interacted: { app.preferences.offeredPermissions = true }, close: close)
            .frame(width: 500, height: guide.ready && guide.remaining.isEmpty ? 640 : 400)
            .macLook()
            // macOS keeps an app open while a sheet waits. Nothing in this one can be lost, and an update must get through.
            .background(WindowReader { $0?.preventsApplicationTerminationWhenModal = false })
            .task { await guide.refresh() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                Task { await guide.refresh() }
            }
    }
}

struct PermissionSettings: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        PageScroll {
            if !app.permissions.ready {
                ProgressView().frame(maxWidth: .infinity, minHeight: 120)
            }
            PermissionRows(guide: app.permissions, stopKeepingAwake: {
                app.preferences.awakeForPhone = false
                app.updateKeepAwake()
                Task { await app.permissions.refresh() }
            })
        }
        .task { await app.permissions.refresh() }
        .onDisappear { app.permissions.cancel() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await app.permissions.refresh() }
        }
    }
}
