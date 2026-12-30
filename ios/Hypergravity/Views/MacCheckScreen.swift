import SwiftUI

struct MacCheckScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.scenePhase) private var phase
    @State private var facts: MacFacts?
    @State private var problem: String?
    @State private var refresh = 0
    @State private var viewer = ScreenViewer()
    @State private var preparing = false
    @State private var keyboard = false
    @State private var trackpad = false
    @State private var tapKeys: Set<String> = []

    var body: some View {
        VStack(spacing: 0) {
            if viewer.id != nil {
                VStack {
                    if let image = viewer.image, phase == .active {
                        PhoneDisplay(image: image, control: viewer.controlling, trackpad: trackpad) { input in
                            viewer.input(input.taking(&tapKeys))
                        }
                        .id(trackpad).frame(maxWidth: .infinity, maxHeight: .infinity)
                        if viewer.controlling && !keyboard {
                            Picker(ScreenWords.remote, selection: $trackpad) {
                                Text(ScreenWords.direct).tag(false)
                                Text(ScreenWords.trackpad).tag(true)
                            }
                            .pickerStyle(.segmented)
                            .padding(.horizontal, Space.side)
                            .onChange(of: trackpad) { _, _ in tapKeys = [] }
                        }
                    } else {
                        ScreenConnecting(verified: viewer.live)
                    }
                    ScreenControls(ready: viewer.image != nil, control: viewer.controlling, notice: viewer.notice,
                                   keyboard: $keyboard, tapKeys: $tapKeys, trackpad: trackpad, stop: { viewer.stop() }) {
                        OwnerKeyboard(send: viewer.input)
                    }
                }
                .screen()
                .hiddenInPictures(true)
            } else {
                check
            }
        }
        .onChange(of: phase) { _, next in
            if next == .background || next != .active && viewer.live { viewer.stop() }
        }
        .onChange(of: appState.deviceIdentity) { old, next in
            if next?.rights != .all || next?.kind != .phone || next?.id != old?.id {
                viewer.stop()
                facts = nil
                refresh += 1
            }
        }
        .onChange(of: appState.networkGeneration) { _, _ in
            if viewer.id != nil { viewer.stop(ScreenWords.away) }
            facts = nil
            refresh += 1
        }
        .onChange(of: appState.isConnected) { _, connected in
            if !connected { viewer.stop(ScreenWords.away); facts = nil }
            refresh += 1
        }
        .onDisappear { viewer.stop() }
    }

    private var check: some View {
        VStack(spacing: 0) {
            ScreenHead(title: ScreenWords.remote) {
                IconButton(.refresh, ScreenWords.retry, color: HG.muted, action: retry)
            }
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    Text(appState.activeComputerTitle).type(.rowStrong).foregroundStyle(HG.ink)
                        .padding(.horizontal, Space.side).padding(.top, 16)
                    MacCheckDetails(facts: facts, problem: problem, notice: viewer.notice, open: open)
                }
            } bottom: {
                MacCheckActions(facts: facts, retry: problem != nil, preparing: preparing, open: open,
                                start: start, prepare: prepare, refresh: retry)
            }
        }
        .screen()
        .task(id: "\(phase == .active)-\(refresh)-\(appState.networkGeneration)") {
            guard phase == .active else { return }
            repeat {
                await read()
                let settingUp = facts?.prepared == true && facts?.hint != nil
                try? await Task.sleep(for: .seconds(settingUp ? 3 : 15))
            } while !Task.isCancelled && problem == nil
        }
    }

    private func retry() {
        viewer.notice = nil
        refresh += 1
    }

    private func start(mode: String) {
        guard phase == .active, appState.isConnected, facts?.allows(mode) == true,
              let client = appState.apiClient, let device = appState.deviceIdentity,
              device.rights == .all, device.kind == .phone else { return }
        facts = nil
        keyboard = false
        trackpad = false
        tapKeys = []
        viewer.start(client: client, device: device.id, mode: mode)
    }

    private func prepare() {
        guard phase == .active, !preparing, facts?.canPrepare == true, let client = appState.apiClient,
              let device = appState.deviceIdentity, device.rights == .all, device.kind == .phone else { return }
        preparing = true
        Task {
            defer { preparing = false }
            do {
                try await appState.registerScreen(device: device.id, client: client)
                guard client === appState.apiClient, device.id == appState.deviceIdentity?.id else { return }
                viewer.notice = nil
                refresh += 1
            } catch {
                guard client === appState.apiClient, device.id == appState.deviceIdentity?.id else { return }
                viewer.notice = ScreenWords.phoneFailed
            }
        }
    }

    private func open(_ item: MacFacts.Waiting) {
        navigator.openSession(id: item.session, in: appState, tipJar: tipJar)
    }

    private func read() async {
        guard let client = appState.apiClient else {
            facts = nil
            problem = ScreenWords.offline
            return
        }
        do {
            let next = try await client.checkMac()
            guard !Task.isCancelled, client === appState.apiClient else { return }
            facts = next
            problem = nil
        } catch {
            guard !Task.isCancelled, client === appState.apiClient else { return }
            facts = nil
            switch (error as? APIError)?.statusCode {
            case 404: problem = ScreenWords.update
            case 403: problem = ScreenWords.denied
            default: problem = ScreenWords.offline
            }
        }
    }
}
