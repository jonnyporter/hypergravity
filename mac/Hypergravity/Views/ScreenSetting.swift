import LocalAuthentication
import SwiftUI

/// Connectivity is separate from permission to use the screen. Neither option can
/// unlock the computer or give a phone access without a local confirmation.
struct RemoteReach: View {
    @Environment(AppModel.self) private var app
    var includeRelay = true

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if includeRelay, let settings = app.settings {
                SwitchRow(title: Copy.Screen.labelReachThisMacFromAnywhere,
                          note: settings.relayEnabled
                              ? (settings.relayConnected ? ScreenWords.relayOnline : ScreenWords.relayOffline)
                              : Copy.Screen.labelUsesAnEndToEndEncryptedRelay, hasRule: false,
                          isOn: Binding(get: { settings.relayEnabled }, set: { on in
                              Task { await app.change(HelperSettingsChange(relayEnabled: on)) }
                          }))
            }
            SwitchRow(title: Copy.Permissions.awake, note: Copy.Permissions.awakeNote,
                      isOn: Binding(get: { app.preferences.awakeForPhone }, set: { on in
                          app.preferences.awakeForPhone = on
                          app.updateKeepAwake()
                      }))
        }
    }
}

struct ScreenSetting: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var phase
    let device: String
    @State private var granted: Set<String>?
    @State private var revision = 0
    @State private var access: ScreenAccess?
    @State private var review: Review?
    @State private var busy = false
    @State private var failed = false
    @State private var unavailable = false

    var body: some View {
        ScreenOptions(access: access, granted: granted,
                      persistent: app.screens.persistent, busy: busy, failed: failed,
                      unavailable: unavailable || !app.isConnected || app.supervisor.running?.owner != .app,
                      change: change, ask: ask)
        .sheet(item: $review) { choice in
            SureSheet(prompt: choice.prompt, allowed: valid(choice.client, choice.running),
                      submit: { confirm(choice) }, cancel: { review = nil })
                .frame(width: SureSheet.windowWidth)
        }
        .task(id: "\(device)-\(phase == .active)-\(app.isConnected)-\(revision)") {
            guard app.isConnected else { access = nil; granted = nil; return }
            while !Task.isCancelled, let client = app.client {
                if !busy, review == nil {
                    let ticket = revision
                    let value = try? await client.screenAccess(device: device)
                    guard !Task.isCancelled, client === app.client, ticket == revision else { return }
                    if !busy, review == nil {
                        access = value
                        unavailable = value == nil
                        if value?.prepared == true, value?.mode != "off" {
                            let about = try? await client.fetchComputerAbout()
                            guard !Task.isCancelled, client === app.client, ticket == revision else { return }
                            if !busy, review == nil {
                                granted = about.map { Set($0.permissions.filter(\.isGiven).map(\.name)) }
                                // Keep Off available if only the permissions check failed.
                                failed = about == nil
                            }
                        } else { granted = nil }
                    }
                }
                try? await Task.sleep(for: .seconds(phase == .active ? 3 : 10))
            }
        }
    }

    private func ask(_ name: String) {
        guard !busy, let client = app.client, app.isConnected else { return }
        busy = true
        failed = false
        Task {
            defer { busy = false; revision += 1 }
            do {
                let result = try await client.askForComputerPermission(name).permissions
                guard client === app.client, app.isConnected else { return }
                granted = Set(result.filter(\.isGiven).map(\.name))
                if granted?.contains(name) != true { Outside.openComputerPermission(name) }
            } catch { failed = true }
        }
    }

    private struct Review: Identifiable {
        let id = UUID()
        let mode: String
        let client: APIClient
        let running: HelperSupervisor.Running
        let decision: Sure.Decision
        let prompt: SurePrompt
    }

    private func valid(_ client: APIClient, _ running: HelperSupervisor.Running) -> Bool {
        app.isConnected && client === app.client && running.owner == .app && app.supervisor.running == running
            && app.phones.contains { $0.id == device && $0.kind == .phone && $0.hasFullRights }
    }

    private func change(_ mode: String) {
        guard mode != access?.mode, !busy, review == nil else { return }
        guard let client = app.client, let running = app.supervisor.running, valid(client, running) else {
            failed = true
            return
        }
        busy = true
        failed = false
        Task {
            defer { busy = false; revision += 1 }
            do {
                if mode == "off" {
                    app.screens.forget(device)
                    let result = try await client.setScreenAccess(device: device, mode: mode)
                    guard valid(client, running) else { throw APIError.notConfigured }
                    access = result
                    granted = nil
                    return
                }
                // Show the server's actual phone and scope in this window before
                // authentication changes the key window. Never infer consent from Touch ID.
                let decision = try await client.prepareScreenAccess(device: device, mode: mode)
                guard valid(client, running) else { throw APIError.notConfigured }
                review = Review(mode: mode, client: client, running: running, decision: decision,
                                prompt: SurePrompt(decision.facts, client: client))
            } catch {
                failed = true
            }
        }
    }

    private func confirm(_ choice: Review) {
        guard !busy, review?.id == choice.id, choice.prompt.armed, !choice.prompt.finished else { return }
        choice.prompt.accept()
        review = nil
        guard valid(choice.client, choice.running) else { failed = true; return }
        busy = true
        failed = false
        Task {
            defer { busy = false; revision += 1 }
            let context = LAContext()
            defer { context.invalidate() }
            do {
                guard try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: ScreenWords.confirmMac),
                      valid(choice.client, choice.running) else { failed = true; return }
                let result = try await choice.client.applyScreenAccess(
                    choice.decision, device: device, mode: choice.mode
                )
                guard valid(choice.client, choice.running) else { throw APIError.notConfigured }
                access = result
                granted = nil
                app.screens.remember(result.decision, device: device, mode: choice.mode)
            } catch {
                failed = true
            }
        }
    }
}

struct ScreenOptions: View {
    let access: ScreenAccess?
    let granted: Set<String>?
    let persistent: Bool
    let busy: Bool
    let failed: Bool
    let unavailable: Bool
    let change: (String) -> Void
    let ask: (String) -> Void

    private func description(_ step: ScreenAccess.Step) -> String {
        switch step {
        case .phone: ScreenWords.setupPhone
        case .choose: ScreenWords.pairingNote
        case .checking: ScreenWords.checking
        case .recording, .input: ScreenWords.allowHands
        case .viewOnly: ScreenWords.viewAllowed
        case .control: ScreenWords.controlAllowed
        case .unavailable: ScreenWords.unavailable
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if unavailable {
                MacRowText(title: ScreenWords.settings, note: ScreenWords.unavailable, noteLines: nil)
            } else if let access {
                let mode = access.mode ?? "off"
                let step = access.setup(granted: granted)
                let prepared = access.prepared == true && step != .unavailable
                MacRowText(title: ScreenWords.remote, note: description(step), isStrong: true, noteLines: nil)
                    .fixedSize(horizontal: false, vertical: true)
                SegmentRow(label: ScreenWords.settings, options: ["off", "see", "control"],
                           selection: Binding(get: { mode }, set: change), minHeight: 32) {
                    $0 == "off" ? ScreenWords.off : $0 == "see" ? ScreenWords.see : ScreenWords.control
                }
                .disabled(busy || !prepared)
                .opacity(busy || !prepared ? 0.6 : 1)
                if busy {
                    ProgressView().controlSize(.small).accessibilityLabel(ScreenWords.checking)
                }
                if step == .recording || step == .input {
                    Button(step == .recording ? ScreenWords.allowScreen : ScreenWords.allowInput) {
                        ask(step == .recording ? "screen" : "accessibility")
                    }
                    .buttonStyle(.macPill(height: 32)).disabled(busy)
                }
                if mode != "off", prepared {
                    Text(persistent ? ScreenWords.saved : ScreenWords.untilQuit)
                        .type(.macNote).foregroundStyle(persistent ? HG.muted : HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if failed { Text(ScreenWords.changed).type(.macNote).foregroundStyle(HG.bad) }
            } else {
                MacRowText(title: ScreenWords.settings, note: ScreenWords.checking)
            }
        }
    }
}
