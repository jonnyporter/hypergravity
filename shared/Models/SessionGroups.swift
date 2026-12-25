import Foundation

/// The sessions by how they stand, first what needs a person.
struct SessionGroups: Equatable, Sendable {
    struct Group: Equatable, Identifiable, Sendable {
        let state: Work.State
        let title: String
        var sessions: [SessionSummary]

        var id: Work.State { state }

        /// There is more of what is done than one wants to see every time.
        var hidesSome: Bool { state == .done && sessions.count > SessionGroups.fewDone }

        /// The newest few of what is done, and the one that is open wherever it stands.
        func few(with openID: String? = nil) -> [SessionSummary] {
            guard hidesSome else { return sessions }
            let few = Array(sessions.prefix(SessionGroups.fewDone))
            guard let openID, !few.contains(where: { $0.id == openID }), let open = sessions.first(where: { $0.id == openID }) else { return few }
            return few + [open]
        }
    }

    /// So many of what is done are shown until someone asks for the rest.
    static let fewDone = 5

    private(set) var groups: [Group] = []

    /// - Parameter kept: how a session stood when someone opened it. It keeps its place in the
    ///   list while it is being read, so that it does not move away under the pointer.
    init(_ sessions: [SessionSummary], kept: [String: Work] = [:]) {
        // An older helper knows three states, under the names they had.
        let knows = sessions.contains { $0.work != nil }
        func place(_ session: SessionSummary) -> Work? {
            guard let work = session.work else { return nil }
            guard let old = kept[session.id], old.state == .ready, work.state == .done, old.why == work.why else { return work }
            return old
        }
        let places = Dictionary(sessions.compactMap { session in place(session).map { (session.id, $0) } }, uniquingKeysWith: { first, _ in first })
        let sorted = sessions.sorted {
            let (a, b) = (places[$0.id]?.order ?? .max, places[$1.id]?.order ?? .max)
            return a == b ? ($0.updatedAt, $0.id) > ($1.updatedAt, $1.id) : a < b
        }
        for state in [Work.State.needsYou, .ready, .working, .done] {
            let these = sorted.filter { (places[$0.id]?.state ?? $0.plainState) == state }
            guard !these.isEmpty else { continue }
            groups.append(Group(state: state, title: knows ? state.title : state.oldTitle, sessions: these))
        }
    }

    /// As they stand in the list, for the number keys.
    var all: [SessionSummary] { groups.flatMap(\.sessions) }

    subscript(_ state: Work.State) -> [SessionSummary] { groups.first { $0.state == state }?.sessions ?? [] }

    var waiting: [SessionSummary] { self[.needsYou] }

    /// The one after the current one among those that need you, starting over at the end.
    func nextWaiting(after id: String?) -> SessionSummary? {
        let waiting = waiting
        guard let id, let index = waiting.firstIndex(where: { $0.id == id }) else { return waiting.first }
        return waiting[(index + 1) % waiting.count]
    }
}

extension Work.State {
    var title: String {
        switch self {
        case .needsYou: return Copy.List.needsYou
        case .ready: return Copy.List.ready
        case .working: return Copy.List.working
        case .done: return Copy.List.done
        }
    }

    fileprivate var oldTitle: String {
        switch self {
        case .needsYou: return "Waiting for you"
        case .done: return "Earlier"
        case .ready, .working: return title
        }
    }
}

extension SessionSummary {
    /// It asks something and cannot go on without an answer.
    var isWaiting: Bool {
        hasPendingApproval || hasPendingQuestion || activeState == .waitingApproval || activeState == .waitingAnswer
    }

    /// Since when something is under way, for a clock that runs. `nil` while nothing is, also while
    /// it waits for an answer.
    var runsSince: Date? {
        switch work?.reason {
        case .checking?: return work?.checks?.at.flatMap(TimestampFormatter.parse)
        case .landing?: return work?.landing?.at.flatMap(TimestampFormatter.parse)
        default: return isActive && !isWaiting ? activeStartedAt.flatMap(TimestampFormatter.parse) : nil
        }
    }

    /// It needs the model that is loaded on the Mac right now.
    var usesLoadedModel: Bool { isActive && worker.isLocal }

    /// As far as it can be told without `work`.
    fileprivate var plainState: Work.State { isWaiting ? .needsYou : isActive ? .working : .done }

    var mark: StatusMark.Kind {
        if let work { return work.mark }
        if isWaiting { return .waiting }
        if isActive { return .working }
        if case let .ended(ending) = RunState(session: self), ending.offersToGoOn { return .unfinished }
        return .done
    }
}

/// The line under a title in a list: why the session stands where it stands, then the folder it
/// works in, which goes first where there is no room.
struct SessionLine: Equatable, Sendable {
    /// Code stands between backticks.
    let reason: String
    var folder: String?

    /// - Parameters:
    ///   - approval: what is open, where it is known better than from the list.
    ///   - question: the same.
    init(_ session: SessionSummary, approval: ApprovalRequest? = nil, question: UserQuestion? = nil) {
        let work = session.work
        if session.isWaiting {
            folder = session.workspaceName
            if let approval {
                let isKnown = work?.reason == .approval && (work?.asks == nil || work?.asks?.id == approval.id)
                reason = isKnown && work?.line.isEmpty == false ? work!.line : ApprovalText(approval).line
            } else if let question {
                reason = question.question.inOneLine
            } else if let work, !work.line.isEmpty {
                // It says what it asks, or that it goes on already. The flag comes a moment later.
                reason = work.line
            } else {
                reason = session.hasPendingQuestion ? Copy.List.asks : Copy.Row.waits
            }
        } else if let work, !work.line.isEmpty {
            reason = work.line
            folder = session.workspaceName
        } else if session.isActive {
            let focus = session.currentFocus?.inOneLine ?? ""
            if let step = session.planSteps.first(where: { $0.status == .inProgress }) {
                reason = step.title
            } else {
                reason = session.activeState == .runningTool && !focus.isEmpty ? focus : session.activeState.workWords
            }
        } else if case let .ended(ending) = RunState(session: session) {
            // As it was before there were reasons.
            reason = "\(session.workspaceName), \(ending.short)"
        } else {
            reason = "\(session.workspaceName), not started"
        }
    }

    /// For help tags and VoiceOver.
    var plain: String { [reason.withoutMarks, folder].compactMap { $0 }.joined(separator: ", ") }
}
