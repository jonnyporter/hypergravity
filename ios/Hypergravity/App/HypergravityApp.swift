import SwiftUI

@main
struct HypergravityApp: App {
    @StateObject private var appState = AppState()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(appState)
                .preferredColorScheme(.dark)
                .tint(HGTheme.accent)
                .onOpenURL { url in
                    appState.handleIncomingURL(url)
                }
        }
    }
}

private struct RootView: View {
    @EnvironmentObject private var appState: AppState

    var body: some View {
        Group {
            if appState.isPaired {
                SessionListView()
            } else {
                PairingView(isModal: false)
            }
        }
        .animation(.easeInOut(duration: 0.2), value: appState.isPaired)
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
