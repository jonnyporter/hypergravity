import SwiftUI

/// Every screen that can lie on top of the home screen.
enum Route: Hashable {
    case mac
    case model(String)
    case getModel
    case loading
    case connection
    case notifications
    case pairAgain
    case byHand
    case phoneLocal
    case phoneEndpoints
    case colors
    case language
    case trackers
    case imports
    case tip
    case projects
    case project(String)
    case projectPiece(path: String, pieceID: String)
    case projectCheckpoint(path: String, checkpoint: ProjectCheckpoint)
    case race(String)
    case group(String)
    case decisions(Set<String>?)
    case nightReport(String)
    case week
    case rules
    case ruleDetail(String)
    case newRule(editingID: String? = nil, prefilledSentence: String? = nil, projectPath: String? = nil)
    case newSession(NewSessionDraft)
    case folder(NewSessionDraft)
    case modelForNew(NewSessionDraft)
    /// An approval looked at from the home screen, without opening its session.
    case approval(sessionID: String, approval: ApprovalRequest)
    /// An approval opened from a notification banner, loaded live by ID.
    case approvalByID(sessionID: String, asksID: String, requiresFaceID: Bool)
    case chat(ChatModel)
    case chatApproval(ChatModel, approvalID: String)
    case chatQuestion(ChatModel, questionID: String)
    case chatChanges(ChatModel)
    /// The checks, a clash or the main branch, as far as they are about this session.
    case chatWork(ChatModel, WorkPlace)
    case chatFiles(ChatModel)
    case chatFile(ChatModel, path: String, line: Int? = nil, word: String? = nil, isAsText: Bool = false)
    /// A table as text, on a screen of its own so that Back leads to the table.
    case tableText(ChatModel, path: String)
    case otherApps(ChatModel)
    case chatEnv(ChatModel, only: String? = nil)
    case chatPreview(ChatModel)
    case chatModels(ChatModel)
    case chatLoading(ChatModel)
    case chatFolder(ChatModel)
    /// Commit and push, or a pull request with what it still needs before.
    case chatCommit(ChatModel, forRequest: Bool = false)
    case chatRestore(ChatModel)

    /// The open conversation this screen belongs to.
    var chat: ChatModel? {
        switch self {
        case let .chat(chat), let .chatApproval(chat, _), let .chatQuestion(chat, _), let .chatChanges(chat),
             let .chatWork(chat, _), let .chatFile(chat, _, _, _, _), let .chatFiles(chat), let .chatEnv(chat, _), let .chatPreview(chat), let .chatModels(chat), let .chatLoading(chat),
             let .chatFolder(chat), let .chatCommit(chat, _), let .chatRestore(chat):
            return chat
        default:
            return nil
        }
    }

    /// Where a fact about the work of a session leads.
    static func page(_ place: WorkPlace, of chat: ChatModel) -> Route {
        place == .changes ? .chatChanges(chat) : .chatWork(chat, place)
    }
}

extension ApprovalRequest: Hashable {
    func hash(into hasher: inout Hasher) { hasher.combine(id) }
}

/// Target line for presenting the why-line sheet without adding cases to `Route`.
struct WhyLineTarget: Equatable, Hashable, Identifiable {
    let path: String
    let file: String
    let line: Int
    var sessionID: String?

    var id: String { "\(path)\u{1F}\(file)\u{1F}\(line)\u{1F}\(sessionID ?? "")" }
}

/// Sheet targets for limits, races, split plans, and session history over relay.
enum WorkersSheetTarget: Equatable, Hashable, Identifiable {
    case race(id: String, sessionID: String?)
    case startRace(project: String, defaultAgentID: String?, isGitRepo: Bool)
    case group(id: String, sessionID: String?)
    case splitPlan(sessionID: String, project: String, isGitRepo: Bool?)
    case workerRuns(agentID: String?, agentName: String, path: String?)

    var id: String {
        switch self {
        case let .race(id, sessionID): return "race:\(id):\(sessionID ?? "")"
        case let .startRace(project, defaultAgentID, isGitRepo): return "startRace:\(project):\(defaultAgentID ?? ""):\(isGitRepo)"
        case let .group(id, sessionID): return "group:\(id):\(sessionID ?? "")"
        case let .splitPlan(sessionID, project, isGitRepo):
            return "splitPlan:\(sessionID):\(project):\(isGitRepo.map(String.init) ?? "unknown")"
        case let .workerRuns(agentID, agentName, path): return "runs:\(agentID ?? "all"):\(agentName):\(path ?? "")"
        }
    }
}

/// Target session and optional initial tab for presenting `TerminalScreen` without adding cases to `Route`.
struct TerminalLaunchTarget: Equatable, Hashable, Identifiable {
    let sessionID: String
    var initialTabID: String?

    var id: String { "\(sessionID)\u{1F}\(initialTabID ?? "")" }
}

@MainActor
final class Navigator: ObservableObject {
    @Published var path: [Route] = [] {
        didSet {
            closeChats(notIn: path, before: oldValue)
            if path.last != .mac, agentDetailID != nil { agentDetailID = nil }
            if path.last != .mac, placeDetailID != nil { placeDetailID = nil }
            if path.last != oldValue.last, workersSheet != nil { workersSheet = nil }

            if let terminalTarget, path.last?.chat?.session.id != terminalTarget.sessionID {
                self.terminalTarget = nil
            }
        }
    }
    /// Agent shown in `AgentDetailSheet`, kept off `Route` so presentation stays a sheet over `MacScreen`.
    @Published var agentDetailID: String?
    /// Place shown in `PlaceDetailSheet`, kept off `Route` so presentation stays a sheet over `MacScreen`.
    @Published var placeDetailID: String?
    /// Active Race, Split plan, or session history sheet owned by the topmost screen.
    @Published var workersSheet: WorkersSheetTarget?
    /// Terminal sheet target presented from `ChatScreen`, kept off `Route` so `HypergravityApp` stays unchanged.
    @Published var terminalTarget: TerminalLaunchTarget?
    private var sessionOpenTask: Task<Void, Never>?

    func open(_ route: Route) {
        workersSheet = nil
        path.append(route)
    }

    func openAgent(_ id: String) { agentDetailID = id }

    func closeAgent() { agentDetailID = nil }

    func openPlace(_ id: String) { placeDetailID = id }

    func closePlace() { placeDetailID = nil }

    func openWorkersSheet(_ target: WorkersSheetTarget) { workersSheet = target }

    func closeWorkersSheet() { workersSheet = nil }

    func openTerminal(for chat: ChatModel, tabID: String? = nil) {
        terminalTarget = TerminalLaunchTarget(sessionID: chat.session.id, initialTabID: tabID)
    }

    func closeTerminal() { terminalTarget = nil }

    func back() {
        workersSheet = nil
        if !path.isEmpty { path.removeLast() }
    }

    func home() {
        cancelSessionOpen()
        agentDetailID = nil
        placeDetailID = nil
        workersSheet = nil
        terminalTarget = nil
        path = []
    }

    func cancelSessionOpen() {
        sessionOpenTask?.cancel()
        sessionOpenTask = nil
    }

    func replaceSessionOpen(with task: Task<Void, Never>) {
        sessionOpenTask?.cancel()
        sessionOpenTask = task
    }

    /// Puts another screen in place of the one on top.
    func replaceTop(with route: Route) {
        var next = path
        if !next.isEmpty { next.removeLast() }
        next.append(route)
        path = next
    }

    /// Goes back to the last screen for which `isTarget` holds.
    func back(to isTarget: (Route) -> Bool) {
        guard let index = path.lastIndex(where: isTarget) else { return }
        path = Array(path[...index])
    }

    /// Leads to the message box, with the start of a message in it if it is empty.
    func ask(_ start: String, in chat: ChatModel) {
        if chat.draft.isEmpty { chat.draft = start }
        chat.wantsTyping = true
        back(to: { $0 == .chat(chat) })
    }

    /// Opens the pull request screen via `chatCommit`, avoiding a new `Route` case in `HypergravityApp`.
    func openRequest(in chat: ChatModel) {
        open(.chatCommit(chat, forRequest: true))
    }

    /// Opens an existing session on `path`, from cached summaries, or by fetching its detail.
    func openSession(id sessionID: String, in appState: AppState, tipJar: TipJarManager) {
        openSession(id: sessionID, messageID: nil, in: appState, tipJar: tipJar)
    }

    /// Opens a session summary (caching archived rows so refreshes keep them open) and optionally
    /// scrolls the conversation to `messageID`.
    func openSession(
        _ session: SessionSummary,
        messageID: String? = nil,
        in appState: AppState,
        tipJar: TipJarManager
    ) {
        if session.isArchived || !appState.sessions.contains(where: { $0.id == session.id }) {
            appState.cacheSession(session)
        }
        openSession(id: session.id, messageID: messageID, in: appState, tipJar: tipJar)
    }

    /// Opens an existing session on `path` and optionally scrolls its conversation to `messageID`.
    func openSession(id sessionID: String, messageID: String?, in appState: AppState, tipJar: TipJarManager) {
        guard !sessionID.isEmpty else { return }
        if let openChat = path.last(where: { $0.chat?.session.id == sessionID })?.chat {
            cancelSessionOpen()
            openChat.jump(to: messageID)
            if path.last != .chat(openChat) {
                back(to: { $0 == .chat(openChat) })
            }
            return
        }
        if let existing = appState.session(id: sessionID),
           let chat = ChatModel(session: existing, appState: appState, tipJar: tipJar) {
            cancelSessionOpen()
            chat.jump(to: messageID)
            open(.chat(chat))
            return
        }
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let task = Task { @MainActor [weak self] in
            do {
                let detail = try await client.fetchSessionDetail(id: sessionID)
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else {
                    return
                }
                appState.upsertLocalSession(detail.session)
                guard let chat = ChatModel(session: detail.session, appState: appState, tipJar: tipJar) else {
                    return
                }
                chat.jump(to: messageID)
                self?.open(.chat(chat))
            } catch {
                guard !Task.isCancelled,
                      !error.isCancellation,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else {
                    return
                }
                appState.lastError = appState.message(for: error)
            }
        }
        replaceSessionOpen(with: task)
    }

    /// Carries out a step of a session, or leads to where someone has to look first.
    func take(_ step: Work.Step, in chat: ChatModel) {
        if step.action == .openRequest {
            openRequest(in: chat)
            return
        }
        switch WorkersNavAction.takePlan(for: step.action, work: chat.work) {
        case let .open(.race(id)):
            openWorkersSheet(.race(id: id, sessionID: chat.session.id))
            return
        case let .open(.group(id)):
            openWorkersSheet(.group(id: id, sessionID: chat.session.id))
            return
        case .open(.splitPlan):
            let project = chat.session.copyOf ?? chat.session.workspacePath
            openWorkersSheet(.splitPlan(
                sessionID: chat.session.id,
                project: project,
                isGitRepo: GroupViewState.inferredIsGitRepo(
                    changesIsGitRepo: chat.changesResponse?.isGitRepo,
                    isInCopy: chat.session.isInCopy,
                    hasMain: chat.work?.main != nil
                )
            ))
            return
        case .blocked:
            return
        case .passthrough:
            break
        }
        switch WorkSteps.place(of: step, in: chat.work) {
        case .answer:
            if let question = chat.socket.pendingQuestions.first { open(.chatQuestion(chat, questionID: question.id)) }
        case let .work(place): open(.page(place, of: chat))
        case .goBack: open(.chatRestore(chat))
        case .pullRequest: openRequest(in: chat)
        case let .web(url): UIApplication.shared.open(url)
        case nil:
            chat.run(step)
            // What it does now is told there.
            if path.last != .chat(chat), step.action?.startsWriting == true { back(to: { $0 == .chat(chat) }) }
        }
    }

    /// A conversation stays connected while any of its screens is open, and no longer.
    private func closeChats(notIn new: [Route], before old: [Route]) {
        let open = Set(new.compactMap(\.chat))
        for chat in Set(old.compactMap(\.chat)) where !open.contains(chat) { chat.close() }
    }
}
