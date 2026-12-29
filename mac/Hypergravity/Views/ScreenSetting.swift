import LocalAuthentication
import SwiftUI

struct ScreenSetting: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var phase
    let device: String
    @State private var permissions: [ComputerPermission] = []
    @State private var access: ScreenAccess?
    @State private var busy = false
    @State private var failed = false
    @State private var unavailable = false

    var body: some View {
        ScreenOptions(access: access, missing: Set(permissions.filter { !$0.isGiven }.map(\.name)),
                      persistent: app.screens.persistent, busy: busy, failed: failed,
                      unavailable: unavailable || !app.isConnected || app.supervisor.running?.owner != .app,
                      change: change, ask: ask)
        .task(id: "\(phase == .active)-\(access?.mode ?? "off")") {
            guard phase == .active, let mode = access?.mode, mode != "off", let client = app.client else { return }
            let about = try? await client.fetchComputerAbout()
            if !Task.isCancelled, client === app.client {
                permissions = about?.permissions ?? []
                if about != nil { failed = false }
            }
        }
        .task(id: app.isConnected) {
            while !Task.isCancelled, app.isConnected, let client = app.client {
                if !busy {
                    let value = try? await client.screenAccess(device: device)
                    guard !Task.isCancelled, client === app.client else { return }
                    if !busy {
                        unavailable = value == nil
                        if let value { access = value }
                    }
                }
                try? await Task.sleep(for: .seconds(4))
            }
        }
    }

    private func ask(_ name: String) {
        guard let client = app.client else { return }
        failed = false
        Task {
            do {
                let result = try await client.askForComputerPermission(name).permissions
                guard client === app.client else { return }
                permissions = result
                if !result.contains(where: { $0.name == name && $0.isGiven }) {
                    Outside.openComputerPermission(name)
                }
            } catch {
                failed = true
            }
        }
    }

    private func change(_ mode: String) {
        guard mode != access?.mode, !busy, let client = app.client,
              let running = app.supervisor.running, running.owner == .app else { return }
        busy = true
        failed = false
        Task {
            defer { busy = false }
            do {
                if mode != "off" {
                    let context = LAContext()
                    defer { context.invalidate() }
                    guard try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: ScreenWords.confirmMac)
                    else { return }
                }
                guard app.isConnected, app.client === client, app.supervisor.running == running else { return }
                if mode == "off" { app.screens.forget(device) }
                let result = try await client.setScreenAccess(device: device, mode: mode)
                guard app.supervisor.running == running, client === app.client else { return }
                access = result
                if mode != "off" {
                    app.screens.remember(result.decision, device: device, mode: mode)
                }
            } catch is CancellationError {
            } catch {
                failed = true
            }
        }
    }
}

struct ScreenOptions: View {
    let access: ScreenAccess?
    let missing: Set<String>
    let persistent: Bool
    let busy: Bool
    let failed: Bool
    let unavailable: Bool
    let change: (String) -> Void
    let ask: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if unavailable {
                MacRowText(title: ScreenWords.settings, note: ScreenWords.unavailable, noteLines: nil)
            } else if let access {
                let mode = access.mode ?? "off"
                let prepared = access.prepared == true
                MacRowText(title: ScreenWords.settings, note: prepared
                           ? (persistent ? ScreenWords.saved : ScreenWords.untilQuit) : ScreenWords.setupPhone, noteLines: nil)
                    .fixedSize(horizontal: false, vertical: true)
                SegmentRow(label: ScreenWords.settings, options: ["off", "see", "control"],
                           selection: Binding(get: { mode }, set: change), minHeight: 32) {
                    $0 == "off" ? ScreenWords.off : $0 == "see" ? ScreenWords.see : ScreenWords.control
                }
                .disabled(busy || !prepared)
                .opacity(busy || !prepared ? 0.6 : 1)
                if mode != "off" {
                    if missing.contains("screen") {
                        Button(ScreenWords.allowScreen) { ask("screen") }.buttonStyle(.macQuiet(HG.ink))
                    }
                    if mode == "control", missing.contains("accessibility") {
                        Button(ScreenWords.allowInput) { ask("accessibility") }.buttonStyle(.macQuiet(HG.ink))
                    }
                }
                if failed { Text(ScreenWords.changed).type(.macNote).foregroundStyle(HG.bad) }
            } else {
                MacRowText(title: ScreenWords.settings, note: ScreenWords.checking)
            }
        }
    }
}
