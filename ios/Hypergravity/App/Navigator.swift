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
    case colors
    case tip
    case projects
    case project(String)
    case projectPiece(path: String, pieceID: String)
    case projectCheckpoint(path: String, checkpoint: ProjectCheckpoint)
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
    case chatEnv(ChatModel)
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
             let .chatWork(chat, _), let .chatFile(chat, _, _, _, _), let .chatFiles(chat), let .chatEnv(chat), let .chatModels(chat), let .chatLoading(chat),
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

@MainActor
final class Navigator: ObservableObject {
    @Published var path: [Route] = [] {
        didSet {
            closeChats(notIn: path, before: oldValue)
            if path.last != .mac, agentDetailID != nil { agentDetailID = nil }
        }
    }
    /// Agent shown in `AgentDetailSheet`, kept off `Route` so presentation stays a sheet over `MacScreen`.
    @Published var agentDetailID: String?
    private var sessionOpenTask: Task<Void, Never>?

    func open(_ route: Route) { path.append(route) }

    func openAgent(_ id: String) { agentDetailID = id }

    func closeAgent() { agentDetailID = nil }

    func back() {
        if !path.isEmpty { path.removeLast() }
    }

    func home() {
        cancelSessionOpen()
        agentDetailID = nil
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
        guard !sessionID.isEmpty else { return }
        if let openChat = path.last(where: { $0.chat?.session.id == sessionID })?.chat {
            cancelSessionOpen()
            if path.last != .chat(openChat) {
                back(to: { $0 == .chat(openChat) })
            }
            return
        }
        if let existing = appState.sessions.first(where: { $0.id == sessionID }),
           let chat = ChatModel(session: existing, appState: appState, tipJar: tipJar) {
            cancelSessionOpen()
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
