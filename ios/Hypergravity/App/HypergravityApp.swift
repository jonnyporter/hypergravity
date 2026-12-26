import CoreSpotlight
import SwiftUI

@main
struct HypergravityApp: App {
    @UIApplicationDelegateAdaptor(PushDelegate.self) private var pushDelegate
    @StateObject private var appState = AppState()
    @StateObject private var tipJar = TipJarManager()
    @StateObject private var navigator = Navigator()
    @StateObject private var pairing = PairingModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView(pushDelegate: pushDelegate, openNotification: openNotification)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
                .environmentObject(pairing)
                .onOpenURL { url in
                    switch DeepLinkRouter.route(for: url) {
                    case let .pair(pairURL):
                        appState.handleIncomingURL(pairURL)
                    case let .session(sessionID):
                        openSessionDeepLink(sessionID)
                    case .ignore:
                        break
                    }
                }
                // A tap on a session in the iPhone's own search.
                .onContinueUserActivity(CSSearchableItemActionType) { activity in
                    openSessionDeepLink(activity.userInfo?[CSSearchableItemActivityIdentifier] as? String)
                }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            switch phase {
            case .active: appState.sceneDidBecomeActive()
            case .background: appState.sceneDidEnterBackground()
            default: break
            }
        }
    }

    private func openSessionDeepLink(_ sessionID: String?) {
        guard appState.isPaired else { return }
        guard let sessionID, !sessionID.isEmpty else {
            navigator.home()
            return
        }
        openChat(sessionID: sessionID, then: nil)
    }

    private func openNotification(_ target: NotificationNavigationTarget) {
        guard appState.isPaired else { return }
        switch target {
        case let .approvalByID(sessionID, asksID, requiresFaceID):
            navigator.cancelSessionOpen()
            if case let .approvalByID(openSession, openAsks, openFace)? = navigator.path.last,
               openSession == sessionID, openAsks == asksID, openFace == requiresFaceID {
                return
            }
            navigator.open(.approvalByID(sessionID: sessionID, asksID: asksID, requiresFaceID: requiresFaceID))
        case let .chatQuestion(sessionID, questionID):
            openChat(sessionID: sessionID) { chat in
                navigator.open(.chatQuestion(chat, questionID: questionID))
            }
        case let .chatEnv(sessionID):
            openChat(sessionID: sessionID) { chat in
                navigator.open(.chatEnv(chat))
            }
        case let .chat(sessionID):
            openChat(sessionID: sessionID, then: nil)
        }
    }

    private func openChat(sessionID: String, then followUp: ((ChatModel) -> Void)?) {
        if followUp == nil, case .chat = navigator.path.last, navigator.path.last?.chat?.session.id == sessionID {
            navigator.cancelSessionOpen()
            return
        }
        if let openChat = navigator.path.last(where: { $0.chat?.session.id == sessionID })?.chat {
            navigator.cancelSessionOpen()
            if navigator.path.last != .chat(openChat) {
                navigator.back(to: { $0 == .chat(openChat) })
            }
            followUp?(openChat)
            return
        }
        if let existing = appState.sessions.first(where: { $0.id == sessionID }),
           let chat = ChatModel(session: existing, appState: appState, tipJar: tipJar) {
            navigator.cancelSessionOpen()
            navigator.open(.chat(chat))
            followUp?(chat)
            return
        }
        guard let client = appState.apiClient else {
            navigator.home()
            return
        }
        let expectedGeneration = appState.pairingGeneration
        let task = Task { @MainActor in
            do {
                let detail = try await client.fetchSessionDetail(id: sessionID)
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else {
                    return
                }
                appState.upsertLocalSession(detail.session)
                guard let chat = ChatModel(session: detail.session, appState: appState, tipJar: tipJar) else {
                    navigator.home()
                    return
                }
                navigator.open(.chat(chat))
                followUp?(chat)
            } catch {
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else {
                    return
                }
                navigator.home()
            }
        }
        navigator.replaceSessionOpen(with: task)
    }
}

private struct RootView: View {
    let pushDelegate: PushDelegate
    let openNotification: (NotificationNavigationTarget) -> Void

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
        .onAppear {
            pushDelegate.attach(appState: appState, openTarget: openNotification)
            appState.setActiveSessionID(navigator.path.last?.chat?.session.id)
        }
        .onChange(of: navigator.path.last?.chat?.session.id, initial: true) { _, sessionID in
            appState.setActiveSessionID(sessionID)
        }
        .onChange(of: appState.pendingRuleDetailID, initial: true) { _, ruleID in
            guard let ruleID else { return }
            appState.pendingRuleDetailID = nil
            navigator.open(.ruleDetail(ruleID))
        }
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
        case .notifications: NotificationsScreen()
        case .pairAgain: PairByCamera()
        case .byHand: ManualScreen()
        case .colors: ColorsScreen()
        case .trackers: TrackersScreen()
        case .imports: ImportScreen()
        case .tip: TipScreen()
        case .projects: ProjectsScreen()
        case let .project(path): ProjectScreen(path: path)
        case let .projectPiece(path, pieceID): ProjectPieceScreen(path: path, pieceID: pieceID)
        case let .projectCheckpoint(path, checkpoint): ProjectCheckpointScreen(path: path, checkpoint: checkpoint)
        case let .race(id): RaceScreen(raceID: id)
        case let .group(id): GroupScreen(groupID: id)
        case let .decisions(ids): DecisionsScreen(sessionIDs: ids)
        case .rules: RulesScreen()
        case let .ruleDetail(id): RuleDetailScreen(ruleID: id)
        case let .newRule(editingID, prefilledSentence, projectPath):
            NewRuleScreen(editingID: editingID, prefilledSentence: prefilledSentence, projectPath: projectPath)
        case let .newSession(draft): NewSessionScreen(draft: draft)
        case let .folder(draft):
            FolderScreen(start: draft.folder) { folder in
                draft.folder = folder
                navigator.back()
            }
        case let .modelForNew(draft): ModelForNewScreen(draft: draft)
        case let .approval(sessionID, approval): HomeApprovalScreen(sessionID: sessionID, approval: approval)
        case let .approvalByID(sessionID, asksID, requiresFaceID):
            HomeApprovalScreen(sessionID: sessionID, asksID: asksID, requiresFaceID: requiresFaceID)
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
