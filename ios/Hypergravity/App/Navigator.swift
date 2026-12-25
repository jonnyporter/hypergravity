import SwiftUI

/// Every screen that can lie on top of the home screen.
enum Route: Hashable {
    case mac
    case loading
    case connection
    case pairAgain
    case byHand
    case colors
    case tip
    case newSession(NewSessionDraft)
    case moreChoices(NewSessionDraft)
    case folder(NewSessionDraft)
    case modelForNew(NewSessionDraft)
    /// An approval looked at from the home screen, without opening its session.
    case approval(sessionID: String, approval: ApprovalRequest)
    case chat(ChatModel)
    case chatApproval(ChatModel, approvalID: String)
    case chatQuestion(ChatModel, questionID: String)
    case chatChanges(ChatModel)
    case chatFile(ChatModel, path: String)
    case chatChoices(ChatModel)
    case chatModels(ChatModel)
    case chatLoading(ChatModel)
    case chatFolder(ChatModel)
    case chatCommit(ChatModel)
    case chatRestore(ChatModel)

    /// The open conversation this screen belongs to.
    var chat: ChatModel? {
        switch self {
        case let .chat(chat), let .chatApproval(chat, _), let .chatQuestion(chat, _), let .chatChanges(chat),
             let .chatFile(chat, _), let .chatChoices(chat), let .chatModels(chat), let .chatLoading(chat),
             let .chatFolder(chat), let .chatCommit(chat), let .chatRestore(chat):
            return chat
        default:
            return nil
        }
    }
}

extension ApprovalRequest: Hashable {
    func hash(into hasher: inout Hasher) { hasher.combine(id) }
}

@MainActor
final class Navigator: ObservableObject {
    @Published var path: [Route] = [] {
        didSet { closeChats(notIn: path, before: oldValue) }
    }

    func open(_ route: Route) { path.append(route) }

    func back() {
        if !path.isEmpty { path.removeLast() }
    }

    func home() { path = [] }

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

    /// A conversation stays connected while any of its screens is open, and no longer.
    private func closeChats(notIn new: [Route], before old: [Route]) {
        let open = Set(new.compactMap(\.chat))
        for chat in Set(old.compactMap(\.chat)) where !open.contains(chat) { chat.close() }
    }
}
