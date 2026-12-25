import Foundation

/// Carries out the steps a session offers. Newer helpers do most of them themselves. For older
/// ones the same words lead to what there was before.
@MainActor
final class WorkSteps: ObservableObject {
    /// The step under way. Its button waits, and nothing is done twice.
    @Published private(set) var running: Work.Action?

    private let socket: SessionSocket
    private let git: GitWork
    private let client: APIClient
    /// How it stood when the Mac was told that someone has looked.
    private var seen: String?

    init(socket: SessionSocket, git: GitWork, client: APIClient) {
        self.socket = socket
        self.git = git
        self.client = client
    }

    /// Where a person has to look at something first.
    enum Place: Equatable {
        case answer, goBack, pullRequest
        case work(WorkPlace)
        case web(URL)
    }

    /// `nil` for what is done without another look.
    nonisolated static func place(of step: Work.Step, in work: Work?) -> Place? {
        switch step.action {
        case .answer: return .answer
        case .showChanges: return .work(.changes)
        case .showChecks, .chooseChecks: return .work(.checks)
        case .showClash: return .work(.clash)
        case .showLost: return .work(.main)
        case .goBack: return .goBack
        case .pullRequest: return .pullRequest
        case .openRequest:
            guard let url = work?.request.flatMap({ URL(string: $0.url) }), url.scheme == "https" else { return .pullRequest }
            return .web(url)
        default: return nil
        }
    }

    /// Returns whether it was done. If not, the reason stands where problems of the session do.
    ///
    /// - Parameters:
    ///   - work: what the session stands at, or `nil` for an older helper.
    ///   - approval: the one that was on screen. Another may have come up since.
    ///   - message: for a commit. Without one the Mac takes the title.
    @discardableResult
    func run(_ step: Work.Action, work: Work?, approval: ApprovalRequest? = nil, message: String? = nil) async -> Bool {
        guard running == nil else { return false }
        running = step
        defer { running = nil }
        switch step {
        case .allow, .refuse, .alwaysAllow:
            guard let approval, let decision = step.decision else { return false }
            return await socket.sendApproval(approvalID: approval.id, decision: decision)
        case .stop where socket.agentState.isActive:
            await socket.stopGeneration()
            return true
        default:
            // Whatever it is at by now, stopping it is what was meant.
            let shown = step == .stop ? nil : work
            if work != nil, let isDone = await socket.carryOut(step, shown: shown, message: message) { return isDone }
            return await runTheOldWay(step, message)
        }
    }

    /// For helpers that cannot do the steps themselves.
    private func runTheOldWay(_ step: Work.Action, _ message: String?) async -> Bool {
        switch step {
        case .stop:
            await socket.stopGeneration()
            return true
        case .goOn, .retry:
            return await socket.sendMessage(content: RunEnding.goOn, images: [])
        case .commit:
            if let message { git.message = message }
            _ = await git.commit(thenPush: false)
        case .push:
            await git.push()
        default:
            return false
        }
        // The button stands in the row, so what went wrong has to stand there too.
        if let problem = git.problem { socket.lastError = problem }
        return git.problem == nil
    }

    // MARK: - Having looked

    /// What decides whether the Mac has to be told. A screen asks again when one of these
    /// changes.
    struct Look: Equatable {
        let isDue: Bool
        private let why: String?
        private let order: Int

        /// - Parameter isHere: the conversation is on screen, and nothing lies on it.
        init(_ work: Work?, isHere: Bool) {
            (isDue, why, order) = (isHere && WorkSteps.isNews(work), work?.why, work?.order ?? 0)
        }
    }

    /// Whoever only comes past has not looked.
    nonisolated static let glance = Duration.seconds(1)

    /// Nobody has looked yet at how it stands, and it is no longer at it.
    nonisolated static func isNews(_ work: Work?) -> Bool {
        guard let work else { return false }
        return !work.isSeen && work.state != .working
    }

    /// Tells the Mac that someone is looking, once for each time it came to stand like this.
    func look(at work: Work?) async {
        guard let work, Self.isNews(work) else { return }
        let key = "\(work.why) \(work.order)"
        guard key != seen else { return }
        seen = key
        do {
            if let new = try await client.markSeen(sessionID: socket.sessionID) { socket.take(new) }
        } catch {
            // The next look tells it again.
            seen = nil
        }
    }
}

extension Work.Action {
    /// Somebody goes on writing after it.
    var startsWriting: Bool {
        switch self {
        case .goOn, .retry, .switch, .fixChecks, .fixClash: return true
        default: return false
        }
    }

    /// What it means for an open approval, where it is an answer to one.
    var decision: ApprovalDecision? {
        switch self {
        case .allow: return .approve
        case .refuse: return .reject
        case .alwaysAllow: return .approveAlways
        default: return nil
        }
    }
}
