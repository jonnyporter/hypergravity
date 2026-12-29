import SwiftUI

/// The next session: what is being written for it, and its first message on the way. That goes out at once, or as soon as
/// somebody can work, wherever in the app its person is by then.
@MainActor
final class FirstMessages: ObservableObject {
    /// The one that is being written. The box of the home screen and "New session" are the same, so nothing that was begun
    /// is in two places.
    @Published private(set) var open = NewSessionDraft()
    /// What waits because nobody could work yet, and where it was written.
    @Published private(set) var waiting: QueuedStart?
    private var waitsFrom: NewSessionDraft?
    private var startTask: Task<Void, Never>?
    private var backgroundChat: ChatModel?
    @Published private(set) var isStarting = false
    @Published var problem: String?

    /// What the box at the foot of the list shows.
    var next: NewSessionDraft { waitsFrom ?? open }
    func isWaiting(from draft: NewSessionDraft) -> Bool { waiting != nil && waitsFrom === draft }

    /// The one for a folder. What was begun in another stays there and comes back with it.
    func draft(in folder: String) -> NewSessionDraft {
        guard open.folder != folder else { return open }
        let draft = NewSessionDraft()
        draft.folder = folder
        open = draft
        return draft
    }

    /// From a link: its words take the place of what was begun in that folder.
    func take(_ draft: NewSessionDraft) { open = draft }

    /// Meant for the computer it was written on.
    func leave() {
        startTask?.cancel()
        startTask = nil
        backgroundChat?.close()
        backgroundChat = nil
        isStarting = false
        letGo()
        open = NewSessionDraft()
    }

    // MARK: - Waiting

    func wait(_ message: QueuedStart.Draft, from draft: NewSessionDraft, keys: KeyWatch) {
        guard !isStarting, case let .armed(queued) = QueuedStart.arm(draft: message, keys: keys) else { return }
        (waiting, waitsFrom, problem) = (queued, draft, nil)
    }

    func letGo() { (waiting, waitsFrom) = (nil, nil) }

    /// Words that are being changed do not start by themselves.
    func keep(only message: QueuedStart.Draft, from draft: NewSessionDraft) {
        if isWaiting(from: draft), waiting?.shouldDisarm(draft: message, selectedWorker: nil) == true { letGo() }
    }

    func begin(with worker: Worker, app: AppState, tipJar: TipJarManager, navigator: Navigator) {
        guard let queued = waiting, let draft = waitsFrom, !isStarting else { return }
        letGo()
        start(queued.draft, from: draft, with: worker, app: app, tipJar: tipJar, navigator: navigator)
    }

    // MARK: - Starting

    func start(_ message: QueuedStart.Draft, from draft: NewSessionDraft, with worker: Worker,
               app: AppState, tipJar: TipJarManager, navigator: Navigator) {
        guard !isStarting else { return }
        (isStarting, problem) = (true, nil)
        let generation = app.pairingGeneration
        // Without a session the box is on the home screen itself. Otherwise that has the list, and the new one appears in it.
        let isHomePage = app.sessions.isEmpty && (app.archivedCount ?? 0) == 0
        let acceptsAudio = VoiceComposerPolicy.canRecordAudio(
            worker: worker, agents: app.agents, models: app.modelsWork?.rows ?? app.models, isImportedPhoneSession: false
        )
        startTask?.cancel()
        startTask = Task {
            defer { isStarting = false }
            do {
                let session = try await app.createSession(
                    workspacePath: message.folder, worker: worker, ownCopy: message.ownCopy, repositories: message.repositories,
                    reasoningEffort: message.effort, isFast: message.isFast, agentMode: message.mode, sandboxPolicy: message.sandbox,
                    contextLength: message.contextLength, autoApprove: message.approvesAll, firstWords: message.text, readyID: draft.readyID
                )
                guard !Task.isCancelled, generation == app.pairingGeneration, let chat = ChatModel(session: session, appState: app, tipJar: tipJar) else { return }
                // Until they have arrived they stand in the box of the conversation, so nothing is lost on the way.
                (chat.draft, chat.pictures, chat.linkSource) = (message.text, message.pictures, draft.source)
                if let clip = draft.voice.state.attachedClip {
                    var transfer = VoiceClipHandoff()
                    transfer.put(clip, for: session.id)
                    if let audio = transfer.take(for: chat.session.id, acceptsAudio: acceptsAudio) {
                        chat.voice.state.attachedClip = audio
                        draft.voice.removeClip()
                    }
                }
                let isHere = navigator.path.last == .newSession(draft) || isHomePage && navigator.path.isEmpty
                if isHere {
                    // The first words and the hole behind them stand in the same places there, so nothing slides.
                    var cut = Transaction()
                    cut.disablesAnimations = true
                    withTransaction(cut) { navigator.replaceTop(with: .chat(chat)) }
                }
                draft.letGo(of: message)
                if draft === open { open = NewSessionDraft() }
                chat.open()
                chat.send()
                guard !isHere else { return }
                backgroundChat = chat
                defer {
                    if backgroundChat === chat { backgroundChat = nil }
                }
                // Its person is elsewhere, so nobody else closes it.
                while !Task.isCancelled, generation == app.pairingGeneration, chat.sendingDraft {
                    try? await Task.sleep(for: .milliseconds(200))
                }
                if Task.isCancelled || generation != app.pairingGeneration || navigator.path.allSatisfy({ $0.chat !== chat }) {
                    chat.close()
                }
            } catch {
                guard !Task.isCancelled, generation == app.pairingGeneration else { return }
                problem = app.message(for: error)
            }
        }
    }
}

/// Looks for somebody who can work while a message waits, whatever else is on the screen.
struct StartsWhatWaits: ViewModifier {
    @ObservedObject var first: FirstMessages
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    func body(content: Content) -> some View {
        let isLooking = first.waiting != nil && scenePhase == .active
        content
            .background {
                if isLooking, let work = appState.modelsWork { ModelsWorkWatcher(work: work, isActive: true) }
            }
            .task(id: isLooking) { if isLooking { await appState.watchAgents() } }
            .onChange(of: appState.modelsWork?.rows) { _, _ in if isLooking { appState.syncModelsFromWork() } }
            .onChange(of: isLooking && appState.isConnected ? appState.suggestedWorker : nil, initial: true) { _, worker in
                if let worker { first.begin(with: worker, app: appState, tipJar: tipJar, navigator: navigator) }
            }
            .onChange(of: appState.pairingGeneration) { _, _ in first.leave() }
    }
}
