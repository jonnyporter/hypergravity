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

    private let confirmHook: (@MainActor (ApprovalRequest) async throws -> Bool)?

    init(socket: SessionSocket, git: GitWork, client: APIClient,
         confirmHook: (@MainActor (ApprovalRequest) async throws -> Bool)? = nil) {
        self.confirmHook = confirmHook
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

    /// Confirm sheets for multi-repo actions that call dedicated endpoints instead of `/do`.
    /// Kept outside `Place` because Mac and iPhone switch exhaustively on `Place` in later pieces.
    enum ConfirmSheet: Equatable, Sendable {
        case undoMerge
        case pushAll
    }

    nonisolated static let undoMergePlace: Place = .work(.main)
    nonisolated static let pushAllPlace: Place = .work(.changes)

    /// Returns the confirm sheet required by `step`, or `nil` for actions without a dedicated sheet.
    nonisolated static func confirmSheet(of step: Work.Step, in work: Work?) -> ConfirmSheet? {
        switch step.action {
        case .undoMerge: return .undoMerge
        case .pushAll: return .pushAll
        default: return nil
        }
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
        case .pullRequest, .openRequest: return .pullRequest
        case .undoMerge: return Self.undoMergePlace
        case .pushAll: return Self.pushAllPlace
        default: return nil
        }
    }

    /// Returns a validated `https` URL from a raw string, or `nil` for other schemes or empty hosts.
    nonisolated static func safeHTTPSURL(_ raw: String?) -> URL? {
        guard let raw,
              let url = URL(string: raw),
              url.scheme?.lowercased() == "https",
              let host = url.host,
              !host.isEmpty else {
            return nil
        }
        return url
    }

    /// Returns the validated `https` URL for opening a session's pull request outside the app.
    nonisolated static func safeRequestURL(in work: Work?) -> URL? {
        safeHTTPSURL(work?.request?.url)
    }

    /// Routing decision for an approval action when the request guards a Git hook.
    enum HookActionPlan: Equatable, Sendable {
        case sendStep(hookSHA256: String)
        case sendApproval(ApprovalDecision)
        case rejectMissingHash
    }

    /// Returns `nil` for non-hook approvals. Hook approvals with a hash route through `StepRequest`
    /// so `hook_sha256` travels on the wire; denying still works even if a hash is missing.
    nonisolated static func hookPlan(for step: Work.Action, approval: ApprovalRequest) -> HookActionPlan? {
        guard approval.isHook, step != .allowSite else { return nil }
        if let hash = approval.trimmedHookSHA256 {
            return .sendStep(hookSHA256: hash)
        }
        if step == .refuse {
            return .sendApproval(.reject)
        }
        return .rejectMissingHash
    }

    /// Keeps an approval open when a 409's refreshed `Work` still asks for that exact approval ID.
    nonisolated static func shouldRemoveApproval(_ approvalID: String, afterRefusal work: Work) -> Bool {
        !(work.reason == .approval && work.asks?.id == approvalID)
    }

    /// Matches `SessionSocket.updateToolCallStatusAfterDecision` for hook step outcomes.
    nonisolated static func resolvedToolStatus(for step: Work.Action) -> ToolCallStatus {
        step == .refuse ? .rejected : .running
    }

    /// Returns whether it was done. If not, the reason stands where problems of the session do.
    ///
    /// - Parameters:
    ///   - work: what the session stands at, or `nil` for an older helper.
    ///   - approval: the one that was on screen. Another may have come up since.
    ///   - message: for a commit. Without one the Mac takes the title.
    ///   - agent: who takes over, where somebody has chosen another one than the session offers.
    @discardableResult
    func run(
        _ step: Work.Action, work: Work?, approval: ApprovalRequest? = nil, message: String? = nil,
        agent: String? = nil, model: String? = nil
    ) async -> Bool {
        guard running == nil else { return false }
        running = step
        defer { running = nil }
        switch step {
        case .allow, .refuse, .alwaysAllow, .allowSite:
            guard let approval else { return false }
            if step != .allowSite, let plan = Self.hookPlan(for: step, approval: approval) {
                switch plan {
                case let .sendStep(hash):
                    return await carryOutHook(step, work: work, approval: approval, hookSHA256: hash)
                case let .sendApproval(decision):
                    return await socket.sendApproval(approvalID: approval.id, decision: decision)
                case .rejectMissingHash:
                    socket.lastError = Copy.Hook.missingHash
                    return false
                }
            }
            guard let decision = step.decision else { return false }
            return await socket.sendApproval(approvalID: approval.id, decision: decision)
        case .stop where socket.agentState.isActive:
            await socket.stopGeneration()
            return true
        case .undoMerge, .pushAll:
            // Confirm sheets call `/undo-merge` and `/push-all` directly, keeping `StepRequest` unchanged.
            return false
        default:
            // Whatever it is at by now, stopping it is what was meant.
            let shown = step == .stop ? nil : work
            if work != nil, let isDone = await socket.carryOut(step, shown: shown, message: message, agent: agent, model: model) { return isDone }
            return await runTheOldWay(step, message)
        }
    }

    private func carryOutHook(_ step: Work.Action, work: Work?, approval: ApprovalRequest, hookSHA256: String) async -> Bool {
        guard !socket.submittingApprovalIDs.contains(approval.id) else { return false }
        do {
            if step != .refuse, let confirmHook {
                guard try await confirmHook(approval), !Task.isCancelled else { return false }
            }
            let new = try await client.carryOut(
                step,
                sessionID: socket.sessionID,
                shown: work,
                message: nil,
                hookSHA256: hookSHA256,
                asksID: approval.id
            )
            socket.pendingApprovals.removeAll { $0.id == approval.id }
            let newStatus = Self.resolvedToolStatus(for: step)
            for msgIdx in socket.messages.indices {
                for callIdx in socket.messages[msgIdx].toolCalls.indices
                where socket.messages[msgIdx].toolCalls[callIdx].approvalID == approval.id {
                    socket.messages[msgIdx].toolCalls[callIdx].status = newStatus
                }
            }
            socket.onPendingApprovalsChanged?(!socket.pendingApprovals.isEmpty)
            if let new { socket.take(new) }
            socket.putAwayNotice()
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if case let .refused(reason, new)? = error as? APIError {
                if Self.shouldRemoveApproval(approval.id, afterRefusal: new) {
                    socket.pendingApprovals.removeAll { $0.id == approval.id }
                    socket.onPendingApprovalsChanged?(!socket.pendingApprovals.isEmpty)
                }
                socket.take(new)
                socket.lastError = reason.isEmpty ? Copy.Row.changedMeanwhile : reason
            } else if (error as? APIError)?.statusCode == 409 {
                socket.pendingApprovals.removeAll { $0.id == approval.id }
                socket.onPendingApprovalsChanged?(!socket.pendingApprovals.isEmpty)
                socket.lastError = error.localizedDescription
                await socket.reloadHistory()
            } else {
                socket.lastError = error.localizedDescription
            }
            return false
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
        case .goOn, .retry, .switch, .cleanSwitch, .fixChecks, .fixClash: return true
        default: return false
        }
    }

    /// What it means for an open approval, where it is an answer to one.
    var decision: ApprovalDecision? {
        switch self {
        case .allow: return .approve
        case .refuse: return .reject
        case .alwaysAllow: return .approveAlways
        case .allowSite: return .allowSite
        default: return nil
        }
    }
}

extension ApprovalDecision {
    var hookAction: Work.Action? {
        switch self {
        case .approve: return .allow
        case .reject: return .refuse
        case .approveHook: return .alwaysAllow
        default: return nil
        }
    }
}

extension APIClient {
    /// Notifications and lists can answer without an open conversation.
    func submitDecision(_ decision: ApprovalDecision, for approval: ApprovalRequest) async throws {
        guard approval.isHook else {
            _ = try await submitApproval(approvalID: approval.id, decision: decision)
            return
        }
        guard let action = decision.hookAction,
              let plan = WorkSteps.hookPlan(for: action, approval: approval) else {
            throw APIError.forbidden(Copy.Row.changedMeanwhile)
        }
        switch plan {
        case let .sendStep(hash):
            _ = try await carryOut(action, sessionID: approval.sessionID, shown: nil,
                                   hookSHA256: hash, asksID: approval.id)
        case let .sendApproval(answer):
            _ = try await submitApproval(approvalID: approval.id, decision: answer)
        case .rejectMissingHash:
            throw APIError.forbidden(Copy.Hook.missingHash)
        }
    }
}
