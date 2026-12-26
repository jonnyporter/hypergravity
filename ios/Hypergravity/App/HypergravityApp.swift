import SwiftUI

@main
struct HypergravityApp: App {
    @StateObject private var appState = AppState()
    @StateObject private var tipJar = TipJarManager()
    @StateObject private var navigator = Navigator()
    @StateObject private var pairing = PairingModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
                .environmentObject(pairing)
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
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        NavigationStack(path: $navigator.path) {
            Group {
                if appState.isPaired { HomeScreen() } else { PairScreen() }
            }
            .background(SwipeBack().frame(width: 0, height: 0).accessibilityHidden(true))
            // A screen that takes the place of another of its kind starts anew. Without this it
            // would keep what the other had, and a session would never be opened.
            .navigationDestination(for: Route.self) { RouteScreen(route: $0).id($0) }
        }
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        // Another Mac, or none: whatever is open belongs to the old one.
        .onChange(of: appState.pairingGeneration) { _, _ in navigator.home() }
        .alert(
            "Pair with \(appState.pendingPairingProposal?.macName ?? "another Mac") instead?",
            isPresented: Binding(
                get: { appState.pendingPairingProposal != nil },
                set: { if !$0 { appState.cancelPendingPairing() } }
            ),
            presenting: appState.pendingPairingProposal
        ) { _ in
            Button("Pair", role: .destructive) { appState.confirmPendingPairing() }
            Button("Cancel", role: .cancel) { appState.cancelPendingPairing() }
        } message: { proposal in
            Text("Already paired with \(appState.connectionConfig?.macName ?? "another Mac"). The new Mac is at \(proposal.preferredBaseURL ?? "an unknown address").")
        }
    }
}

/// The screen for each place in the app.
struct RouteScreen: View {
    let route: Route

    @EnvironmentObject private var navigator: Navigator
    @State private var door = FileDoor()

    var body: some View {
        // Names of files lead to their pages wherever they stand in a session.
        screen.opensFiles(route.chat == nil ? nil : door).onAppear {
            guard let chat = route.chat else { return }
            door.open = { [weak navigator, weak chat] spot, _ in
                if let chat { navigator?.open(.chatFile(chat, path: spot.path, line: spot.line, word: spot.word)) }
            }
        }
    }

    @ViewBuilder
    private var screen: some View {
        switch route {
        case .mac: MacScreen()
        case let .model(id): ModelPageScreen(modelID: id)
        case .getModel: GetModelScreen()
        case .loading: LoadingScreen()
        case .connection: ConnectionScreen()
        case .pairAgain: PairByCamera()
        case .byHand: ManualScreen()
        case .colors: ColorsScreen()
        case .tip: TipScreen()
        case .projects: ProjectsScreen()
        case let .project(path): ProjectScreen(path: path)
        case let .projectPiece(path, pieceID): ProjectPieceScreen(path: path, pieceID: pieceID)
        case let .projectCheckpoint(path, checkpoint): ProjectCheckpointScreen(path: path, checkpoint: checkpoint)
        case let .newSession(draft): NewSessionScreen(draft: draft)
        case let .folder(draft):
            FolderScreen(start: draft.folder) { folder in
                draft.folder = folder
                navigator.back()
            }
        case let .modelForNew(draft): ModelForNewScreen(draft: draft)
        case let .approval(sessionID, approval): HomeApprovalScreen(sessionID: sessionID, approval: approval)
        case let .chat(chat): ChatScreen(chat: chat)
        case let .chatApproval(chat, approvalID): ChatApprovalScreen(chat: chat, approvalID: approvalID)
        case let .chatQuestion(chat, questionID): QuestionScreen(chat: chat, questionID: questionID)
        case let .chatChanges(chat): ChangesScreen(chat: chat)
        case let .chatFiles(chat): FilesScreen(chat: chat)
        case let .chatFile(chat, path, line, word, isAsText):
            FileScreen(chat: chat, path: path, target: line == nil && word == nil ? nil : FileTarget(line: line, word: word), isAsText: isAsText)
        case let .chatEnv(chat): EnvScreen(chat: chat)
        case let .chatWork(chat, place): WorkScreen(chat: chat, place: place)
        case let .chatModels(chat): ChatModelsScreen(chat: chat)
        case let .chatLoading(chat): ChatLoadingScreen(chat: chat)
        case let .chatCommit(chat, forRequest): CommitScreen(chat: chat, isForRequest: forRequest)
        case let .chatRestore(chat): RestoreScreen(chat: chat)
        case let .chatFolder(chat):
            FolderScreen(start: chat.session.workspacePath) { folder in
                chat.choose(SessionChanges(folder: folder))
                navigator.back()
            }
        }
    }
}
