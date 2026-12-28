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
    @State private var tapKeys: Set<String> = []

    var body: some View {
        VStack(spacing: 0) {
            if viewer.id != nil {
                VStack {
                    if let image = viewer.image, phase == .active {
                        PhoneDisplay(image: image, control: viewer.controlling) { input in
                            viewer.input(input.taking(&tapKeys))
                        }
                        .id(viewer.id).frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else {
                        ScreenConnecting(verified: viewer.live)
                    }
                    ScreenControls(ready: viewer.image != nil, control: viewer.controlling, notice: viewer.notice,
                                   keyboard: $keyboard, tapKeys: $tapKeys, stop: { viewer.stop() }) {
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
            if next?.rights != .all || next?.id != old?.id {
                viewer.stop()
                facts = nil
                refresh += 1
            }
        }
        .onDisappear { viewer.stop() }
    }

    private var check: some View {
        VStack(spacing: 0) {
            ScreenHead(title: ScreenWords.check) {
                IconButton(.refresh, ScreenWords.retry, color: HG.muted, action: retry)
            }
            ScreenPage {
                MacCheckDetails(facts: facts, problem: problem, notice: viewer.notice, open: open)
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
        guard phase == .active, let client = appState.apiClient, let device = appState.deviceIdentity,
              device.rights == .all, device.kind == .phone else { return }
        facts = nil
        keyboard = false
        tapKeys = []
        viewer.start(client: client, device: device.id, mode: mode)
    }

    private func prepare() {
        guard let client = appState.apiClient, let device = appState.deviceIdentity else { return }
        preparing = true
        Task {
            defer { preparing = false }
            do {
                let key = try ScreenProof.prepare(device.id)
                _ = try await client.offerScreenKey(key)
                viewer.notice = nil
                refresh += 1
            } catch {
                viewer.notice = ScreenWords.failed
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
