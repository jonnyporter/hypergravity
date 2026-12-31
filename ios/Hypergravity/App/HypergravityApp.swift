import CoreSpotlight
import SwiftUI

@main
struct HypergravityApp: App {
    @UIApplicationDelegateAdaptor(PushDelegate.self) private var pushDelegate
    @StateObject private var appState = AppState()
    @StateObject private var tipJar = TipJarManager()
    @StateObject private var navigator = Navigator()
    @StateObject private var pairing = PairingModel()
    @StateObject private var first = FirstMessages()
    @Environment(\.scenePhase) private var scenePhase

    init() {
        SurePrompt.install()
        #if HG_SWIFTMATH
        MathRendererRegistry.useSwiftMath()
        #endif
    }

    var body: some Scene {
        WindowGroup {
            RootView(pushDelegate: pushDelegate, openNotification: openNotification)
                .modifier(StartsWhatWaits(first: first))
                .modifier(WindowReader())
                .safeAreaInset(edge: .top, spacing: 0) { DiskSpaceBanner(client: appState.apiClient) }
                .environment(AppLanguage.shared)
                .environment(\.locale, AppLanguage.locale)
                .onReceive(NotificationCenter.default.publisher(for: AppLanguage.changed)) { _ in
                    appState.languageChanged()
                }
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
                .environmentObject(pairing)
                .environmentObject(first)
                .onContinueUserActivity(CSSearchableItemActionType) { activity in
                    guard let id = activity.userInfo?[CSSearchableItemActivityIdentifier] as? String,
                          let url = SpotlightIndex.sessionURL(for: id),
                          let link = GlanceDeepLink.parse(url) else { return }
                    receive(link)
                }
                .onOpenURL { url in
                    guard let link = GlanceDeepLink.parse(url) else {
                        linkError = GlanceCopy.linkInvalid
                        return
                    }
                    receive(link)
                }
                .task(id: pendingID) {
                    guard deferred != nil else { return }
                    do { try await Task.sleep(for: .seconds(15)) } catch { return }
                    guard deferred != nil else { return }
                    deferred = nil
                    linkError = GlanceCopy.linkMacUnreachable
                }
                .onChange(of: appState.hasLoadedSessions) { _, loaded in
                    if loaded, let link = deferred { receive(link) }
                }
                .onChange(of: appState.connectionIssue != nil) { _, offline in
                    if offline, let link = deferred { receive(link) }
                }
                .onChange(of: appState.pairingGeneration) { _, _ in
                    deferred = nil
                    replacement = nil
                    pairing.reset()
                }
                .sheet(isPresented: Binding(
                    get: { replacement != nil }, set: { if !$0 { replacement = nil } }
                )) {
                    if let draft = replacement {
                        SureLocal(Sure(title: GlanceCopy.linkReplaceDraftTitle, action: GlanceCopy.linkReplaceDraft,
                                       facts: [], undo: Copy.Sure.undo, reversible: false, destructive: true)) {
                            prepare(draft)
                        }
                    }
                }
                .alert(Copy.Screen.labelOpenGuestLinkInYourBrowser, isPresented: Binding( // words: draft
                    get: { guestURL != nil },
                    set: { if !$0 { guestURL = nil } }
                ), presenting: guestURL) { url in
                    Button(Copy.Screen.labelOpen) { UIApplication.shared.open(url) } // words: draft
                    Button(Copy.Screen.labelCancel, role: .cancel) {} // words: draft
                }
                .alert(linkError ?? "", isPresented: Binding(
                    get: { linkError != nil },
                    set: { if !$0 { linkError = nil } }
                )) {}
                .modifier(PhonePage())
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            switch phase {
            case .active: appState.sceneDidBecomeActive()
            case .background: appState.sceneDidEnterBackground()
            default: break
            }
        }
    }

    @State private var pendingID = UUID()
    @State private var deferred: GlanceDeepLink?
    @State private var replacement: PreparedPrompt?
    @State private var guestURL: URL?
    @State private var linkError: String?

    private func receive(_ link: GlanceDeepLink) {
        pendingID = UUID()
        deferred = nil
        replacement = nil
        guestURL = nil
        linkError = nil
        navigator.cancelSessionOpen()
        if case let .pair(url) = link {
            appState.handleIncomingURL(url)
            return
        }
        if case let .guest(guest) = link {
            guestURL = guest.browserURL
            return
        }
        guard appState.isPaired else {
            linkError = GlanceCopy.intentNotPaired
            return
        }
        if case .sessionList = link {
            navigator.home()
            return
        }
        if !appState.hasLoadedSessions && appState.connectionIssue == nil {
            deferred = link
            return
        }
        switch link {
        case .pair, .guest, .sessionList: return
        case .decisions: navigator.open(.decisions(nil))
        case let .project(path):
            guard knownPaths.contains(path) else { linkError = GlanceCopy.linkInvalid; return }
            navigator.open(.project(path))
        case let .newPrompt(project, prompt, from):
            let prepared = PreparedPrompt(project: project, prompt: prompt, from: from, paths: knownPaths)
            // What was begun is never lost to a link without a question.
            let existing = first.next
            if !existing.prompt.isEmpty || !existing.pictures.isEmpty || existing.voice.isBusy || existing.voice.state.attachedClip != nil {
                existing.voice.cancelAll()
                replacement = prepared
            } else {
                prepare(prepared)
            }
        case let .session(id, message, file):
            guard appState.isConnected else { navigator.home(); linkError = GlanceCopy.linkMacUnreachable; return }
            openChat(sessionID: id, refresh: true) { chat in
                switch file {
                case .none: chat.jump(to: message)
                case let .secret(path): navigator.open(.chatEnv(chat, only: path))
                case let .file(path, line):
                    // Only the Mac can resolve links on its disk. Its file handler checks containment.
                    navigator.open(.chatFile(chat, path: path, line: line))
                }
            }
        }
    }

    private var knownPaths: [String] {
        appState.projects.map(\.path) + appState.sessions.map(\.workspacePath)
    }

    private var openDraft: NewSessionDraft? {
        for route in navigator.path.reversed() {
            if case let .newSession(draft) = route { return draft }
        }
        return nil
    }

    private func prepare(_ prompt: PreparedPrompt) {
        let draft = NewSessionDraft(mode: .agent)
        draft.folder = prompt.folder ?? openDraft?.folder
        draft.prompt = prompt.text
        draft.source = prompt.source
        draft.projectWarning = prompt.warning
        first.take(draft)
        if let existing = openDraft {
            navigator.back(to: { $0 == .newSession(existing) })
            navigator.replaceTop(with: .newSession(draft))
        } else {
            navigator.open(.newSession(draft))
        }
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

    private func openChat(sessionID: String, refresh: Bool = false, then followUp: ((ChatModel) -> Void)?) {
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
        if !refresh, let existing = appState.sessions.first(where: { $0.id == sessionID }),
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
                linkError = (error as? APIError)?.statusCode == 404
                    ? GlanceCopy.linkSessionGone : GlanceCopy.linkMacUnreachable
            }
        }
        navigator.replaceSessionOpen(with: task)
    }
}

private struct WindowReader: ViewModifier {
    private struct Room: Equatable {
        var size = CGSize.zero
        var fold: CGRect?
    }

    @Environment(\.dynamicTypeSize) private var type
    @State private var room = Room()

    func body(content: Content) -> some View {
        content
            .environment(\.windowFit, WindowFit(size: room.size, fold: room.fold, largeText: type.isAccessibilitySize))
            .background {
                Color.clear
                    .onGeometryChange(for: Room.self) { place in
                        var room = Room(size: place.size)
                        #if compiler(>=6.4)
                        if #available(iOS 27.1, *) {
                            // Only a partly closed display has one.
                            room.fold = place.reservedRegions(kind: .division).first?.frame
                        }
                        #endif
                        return room
                    } action: { room = $0 }
                    .ignoresSafeArea(.keyboard)
            }
    }
}

private struct PhonePage: ViewModifier {
    @State private var page = ConfirmationPage()

    func body(content: Content) -> some View {
        content.environment(\.confirmationPage, page)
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
                if appState.isPaired { HomeColumns().modifier(PhonePermissionOffer()) } else { PairScreen().modifier(FoldPage()) }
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
    }
}

/// The first screen. Where there is room for two columns, the box to write in stands open beside the list.
private struct HomeColumns: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var first: FirstMessages
    @Environment(\.windowFit) private var fit

    /// Before there is a session, the box is the whole page.
    private var hasList: Bool {
        !appState.sessions.isEmpty || (appState.archivedCount ?? 0) > 0 || appState.launchList?.rows.isEmpty == false
    }

    var body: some View {
        let width = hasList ? fit.sidebar : nil
        // The list keeps its place in the view tree through every resize.
        HStack(spacing: 0) {
            HomeScreen().frame(width: width)
            if width != nil {
                (fit.fold == nil ? HG.rule : Color.clear)
                    .frame(width: fit.gap)
                    .ignoresSafeArea(.container, edges: .vertical)
                FirstMessage(draft: first.next, isOnTop: navigator.path.isEmpty, typesAtOnce: false, hasHole: false) { EmptyView() }
                    .id(ObjectIdentifier(first.next))
            }
        }
        .screen()
        .modifier(FoldPage(columns: hasList))
    }
}

/// The screen for each place in the app.
struct RouteScreen: View {
    let route: Route

    @EnvironmentObject private var navigator: Navigator
    @State private var door = FileDoor()
    @State private var fileSearch = ""

    var body: some View {
        // Names of files lead to their pages wherever they stand in a session.
        screen.modifier(fold).opensFiles(route.chat == nil ? nil : door).onAppear {
            guard let chat = route.chat else { return }
            door.open = { [weak navigator, weak chat] spot, _ in
                if let chat { navigator?.open(.chatFile(chat, path: spot.path, line: spot.line, word: spot.word)) }
            }
        }
    }

    private var fold: FoldPage {
        switch route {
        case .chat, .chatChanges, .chatFile: FoldPage(columns: true)
        default: FoldPage()
        }
    }

    @ViewBuilder
    private var screen: some View {
        switch route {
        case .mac: MacScreen()
        case .macCheck: MacCheckScreen()
        case .settings: SettingsScreen()
        case .appsHere: AppsHereScreen()
        case let .model(id): ModelPageScreen(modelID: id)
        case .getModel: GetModelScreen()
        case .downloadedModels: DownloadedModelsScreen()
        case .loading: LoadingScreen()
        case .connection: ConnectionScreen()
        case .notifications: NotificationsScreen()
        case .pairAgain: PairByCamera()
        case .byHand: ManualScreen(editsCurrent: false)
        case .editAddress: ManualScreen(editsCurrent: true)
        case .phoneLocal: PhoneLocalScreen()
        case .phoneEndpoints: PhoneEndpointsScreen()
        case .colors: ColorsScreen()
        case .voice: VoiceScreen()
        case .language: LanguageScreen()
        case .trackers: TrackersScreen()
        case .imports: ImportScreen()
        case .tip: TipScreen()
        case .projects: ProjectsScreen()
        case .findProject:
            FolderScreen(start: nil) { folder in
                navigator.back()
                navigator.open(.project(folder))
            }
        case let .project(path): ProjectScreen(path: path)
        case let .projectPiece(path, pieceID): ProjectPieceScreen(path: path, pieceID: pieceID)
        case let .projectCheckpoint(path, checkpoint): ProjectCheckpointScreen(path: path, checkpoint: checkpoint)
        case let .race(id): RaceScreen(raceID: id)
        case let .group(id): GroupScreen(groupID: id)
        case let .decisions(ids): DecisionsScreen(sessionIDs: ids)
        case let .nightReport(id): NightReportScreen(shiftID: id)
        case .week: WeekScreen()
        case .rules: RulesScreen()
        case let .ruleDetail(id): RuleDetailScreen(ruleID: id)
        case let .newRule(editingID, prefilledSentence, projectPath):
            NewRuleScreen(editingID: editingID, prefilledSentence: prefilledSentence, projectPath: projectPath)
        case let .newSession(draft): NewSessionScreen(draft: draft)
        case let .folder(draft):
            FolderScreen(start: WithoutProject.covers(draft.folder) ? nil : draft.folder) { folder in
                draft.work(in: folder)
                navigator.back()
            }
        case let .approval(sessionID, approval): HomeApprovalScreen(sessionID: sessionID, approval: approval)
        case let .approvalByID(sessionID, asksID, requiresFaceID):
            HomeApprovalScreen(sessionID: sessionID, asksID: asksID, requiresFaceID: requiresFaceID)
        case let .chat(chat):
            ReadingColumns {
                SessionIndex(chat: chat)
            } detail: {
                ChatScreen(chat: chat)
            }
        case let .chatApproval(chat, approvalID): ChatApprovalScreen(chat: chat, approvalID: approvalID)
        case let .chatQuestion(chat, questionID): QuestionScreen(chat: chat, questionID: questionID)
        case let .chatChanges(chat): ChangesScreen(chat: chat)
        case let .chatFiles(chat): FilesScreen(chat: chat, search: $fileSearch)
        case let .otherApps(chat): ComputerScreen(chat: chat)
        case let .tableText(chat, path): FileScreen(chat: chat, path: path, isTableText: true)
        case let .chatFile(chat, path, line, word, isAsText):
            ReadingColumns {
                FilesScreen(chat: chat, search: $fileSearch, besideFile: path)
            } detail: {
                FileScreen(chat: chat, path: path, target: line == nil && word == nil ? nil : FileTarget(line: line, word: word), isAsText: isAsText)
            }
        case let .chatEnv(chat, only): EnvScreen(chat: chat, only: only)
        case let .chatPreview(chat): PreviewScreen(chat: chat)
        case let .chatWork(chat, place): WorkScreen(chat: chat, place: place)
        case let .chatCommit(chat, forRequest): CommitScreen(chat: chat, isForRequest: forRequest)
        case let .chatRestore(chat): RestoreScreen(chat: chat)
        case let .chatFolder(chat):
            // The folder of work without a project is only there once it holds a file.
            FolderScreen(start: chat.session.withoutProject ? nil : chat.session.workspacePath) { folder in
                chat.choose(SessionChanges(folder: folder))
                navigator.back()
            }
        }
    }
}
