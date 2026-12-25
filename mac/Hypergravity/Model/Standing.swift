import Foundation

/// How an open session stands: what the list knows, what the live connection knows a moment
/// earlier, and the row above the message box that both make.
@MainActor
struct Standing {
    let work: Work?
    let run: RunState
    let approval: ApprovalRequest?
    let question: UserQuestion?
    let isInReach: Bool
    /// The answer that is on its way to the Mac.
    let sending: Work.Action?
    let row: WorkRow?

    init(_ session: SessionSummary, _ socket: SessionSocket, _ window: WindowModel, _ app: AppModel) {
        // Once the conversation has been read, the connection knows best what is open. Before
        // that, and while it is lost, the list does.
        let isLive = socket.hasHistory && socket.connectionState.isConnected
        approval = socket.pendingApprovals.first ?? (isLive ? nil : app.approval(for: session.id))
        question = socket.pendingQuestions.first ?? (isLive ? nil : app.question(for: session.id))
        // Nothing is lost while it is still being opened.
        isInReach = app.isConnected && (socket.connectionState.isConnected || !socket.hasHistory)
        work = socket.work ?? session.work
        if let approval, socket.submittingApprovalIDs.contains(approval.id) {
            sending = .allow
        } else if let question, socket.submittingQuestionIDs.contains(question.id) {
            sending = .answer
        } else {
            sending = nil
        }
        run = Self.run(session, socket, app)
        var row = WorkRow(work, now: WorkRow.Now(
            run: run, approval: approval, question: question, steps: Self.plan(session, socket), isInReach: isInReach,
            isInSight: approval.map(window.canAnswer) ?? false, isSettling: socket.isBetweenRuns(work)
        ))
        if window.openApproval == nil, let place = window.side?.place { row?.leaveOut(place, of: work) }
        self.row = row
    }

    static func plan(_ session: SessionSummary, _ socket: SessionSocket) -> [PlanStep] {
        socket.planSteps.isEmpty ? session.planSteps : socket.planSteps
    }

    /// What it does now, or how it ended.
    private static func run(_ session: SessionSummary, _ socket: SessionSocket, _ app: AppModel) -> RunState {
        // The list knows it before the conversation has been read.
        guard socket.hasHistory || socket.agentState.isActive else { return RunState(session: session) }
        var words: String? = socket.agentState.workWords(detail: socket.statusDetail, messages: socket.messages)
        if socket.agentState == .loadingModel, let load = socket.modelLoadProgress {
            words = "Loading \(app.modelName(load.modelID)), \(load.percentText)"
        }
        return RunState(
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            workWords: words,
            run: socket.lastRun ?? session.lastRun,
            steps: plan(session, socket),
            messages: socket.messages,
            updatedAt: session.updatedAt
        )
    }
}
