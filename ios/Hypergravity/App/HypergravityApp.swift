import SwiftUI

@main
struct HypergravityApp: App {
    @StateObject private var appState = AppState()
    @StateObject private var tipJar = TipJarManager()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(appState)
                .environmentObject(tipJar)
                .preferredColorScheme(.dark)
                .tint(HGTheme.accent)
                .onOpenURL { url in
                    appState.handleIncomingURL(url)
                }
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .active: appState.sceneDidBecomeActive()
            case .background: appState.sceneDidEnterBackground()
            default: break
            }
        }
    }
}

private struct RootView: View {
    @EnvironmentObject private var appState: AppState

    var body: some View {
        ZStack {
            if appState.isPaired {
                SessionListView()
                    .transition(.opacity)
            } else {
                PairingView(isModal: false)
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.35), value: appState.isPaired)
        .alert(
            "Replace pairing with \(appState.pendingPairingProposal?.macName ?? "new Mac")?",
            isPresented: Binding(
                get: { appState.pendingPairingProposal != nil },
                set: { isPresented in
                    if !isPresented {
                        appState.cancelPendingPairing()
                    }
                }
            ),
            presenting: appState.pendingPairingProposal
        ) { _ in
            Button("Replace", role: .destructive) {
                appState.confirmPendingPairing()
            }
            Button("Cancel", role: .cancel) {
                appState.cancelPendingPairing()
            }
        } message: { proposal in
            let endpoint = proposal.preferredBaseURL ?? "unknown host"
            Text("Hypergravity is currently paired with \(appState.connectionConfig?.macName ?? "another Mac"). Switch to \(proposal.macName) (\(endpoint))?")
        }
    }
}
