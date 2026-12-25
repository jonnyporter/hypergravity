import Foundation

/// The sessions in the order they need you.
struct SessionGroups: Equatable {
    var waiting: [SessionSummary] = []
    var working: [SessionSummary] = []
    var earlier: [SessionSummary] = []

    init(_ sessions: [SessionSummary]) {
        for session in sessions.sorted(by: { $0.updatedAt > $1.updatedAt }) {
            if session.isWaiting {
                waiting.append(session)
            } else if session.isActive {
                working.append(session)
            } else {
                earlier.append(session)
            }
        }
    }

    /// As they stand in the sidebar, for the number keys.
    var all: [SessionSummary] { waiting + working + earlier }

    /// The one after the current one among those that wait, starting over at the end.
    func nextWaiting(after id: String?) -> SessionSummary? {
        guard let id, let index = waiting.firstIndex(where: { $0.id == id }) else { return waiting.first }
        return waiting[(index + 1) % waiting.count]
    }
}

extension SessionSummary {
    var isWaiting: Bool { hasPendingApproval || hasPendingQuestion }

    var mark: StatusMark.Kind {
        if isWaiting { return .waiting }
        if isActive { return .working }
        if case let .ended(ending) = RunState(session: self), ending.offersToGoOn { return .unfinished }
        return .done
    }

    var startedAt: Date? { activeStartedAt.flatMap(TimestampFormatter.parse) }
}

/// One quiet line about a session.
enum SessionWords {
    /// - Parameter step: what it does right now, where that is known better than from the list.
    static func line(_ session: SessionSummary, approval: ApprovalRequest?, question: UserQuestion?, step: String? = nil) -> String {
        if session.isWaiting {
            if let approval { return sentence(approval) }
            if let question { return question.question }
            return session.hasPendingQuestion ? "Asks you something" : "Waits for you"
        }
        guard session.isActive else {
            let folder = PathWords.name(session.workspacePath)
            guard case let .ended(ending) = RunState(session: session) else { return "\(folder), not started yet" }
            return "\(folder), \(ending.short)"
        }
        if let step { return step }
        if session.activeState == .runningTool, let focus = session.currentFocus, !focus.isEmpty { return focus }
        return session.activeState.workWords
    }

    static func sentence(_ approval: ApprovalRequest) -> String {
        let text = ApprovalText(approval)
        return text.wants + (text.wantsCode.map { " " + $0 } ?? "")
    }

    /// Looks in titles, folders and what is under way, without regard to case or accents.
    static func matches(_ session: SessionSummary, _ search: String) -> Bool {
        let words = search.split(whereSeparator: \.isWhitespace)
        let text = [session.title, PathWords.name(session.workspacePath), session.currentFocus ?? ""].joined(separator: " ")
        return words.allSatisfy { text.localizedStandardContains($0) }
    }
}

extension ApprovalRequest {
    /// Whether all of it is one short command that stays inside the folder. Only then may a
    /// notification offer to approve it, since nothing is left unseen.
    var fitsInNotification: Bool {
        let text = ApprovalText(self)
        return text.isCommand && text.canApproveFromCard(self)
    }
}

/// Something worth a notification.
enum SessionNews: Equatable, Sendable {
    case approval(SessionSummary, ApprovalRequest)
    case question(SessionSummary, UserQuestion)
    case done(SessionSummary)
    /// The helper went away while it worked.
    case cutOff(SessionSummary)

    /// What happened between two looks at the sessions.
    static func between(
        old: [SessionSummary], new: [SessionSummary],
        known: Set<String>, approvals: [ApprovalRequest], questions: [UserQuestion], isAfterLoss: Bool = false
    ) -> [SessionNews] {
        let before = Dictionary(old.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var news: [SessionNews] = []
        for session in new {
            for approval in approvals where approval.sessionID == session.id && !known.contains(approval.id) {
                news.append(.approval(session, approval))
            }
            for question in questions where question.sessionID == session.id && !known.contains(question.id) {
                news.append(.question(session, question))
            }
            if let was = before[session.id], was.isActive, !session.isActive, !session.isWaiting {
                news.append(isAfterLoss ? .cutOff(session) : .done(session))
            }
        }
        return news
    }
}
