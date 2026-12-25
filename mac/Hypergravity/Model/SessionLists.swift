import Foundation

extension SessionSummary {
    var startedAt: Date? { activeStartedAt.flatMap(TimestampFormatter.parse) }
}

/// Words about a session that a view has no room for.
enum SessionWords {
    /// What an approval is about, for a notification.
    static func sentence(_ approval: ApprovalRequest) -> String {
        let text = ApprovalText(approval)
        return text.wants + (text.wantsCode.map { " " + $0 } ?? "")
    }

    /// Looks in titles, folders and what is under way, without regard to case or accents.
    static func matches(_ session: SessionSummary, _ search: String) -> Bool {
        let words = search.split(whereSeparator: \.isWhitespace)
        let text = [session.title, session.workspaceName, session.currentFocus ?? ""].joined(separator: " ")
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
