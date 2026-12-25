import SwiftUI

/// One approval on a screen of its own: what would happen, line by line, and the two buttons.
/// They answer for this approval only. If it was answered elsewhere they are gone.
struct ApprovalScreen: View {
    let title: String
    let approval: ApprovalRequest?
    /// What the Mac offers for it.
    var work: Work?
    var reason: String?
    var folder: String?
    var isStillOpen = true
    var isSending = false
    var problem: String?
    /// The way to the conversation, from the home screen.
    var onOpenSession: (() -> Void)?
    /// Ends the whole run, where there is a connection to it.
    var onStop: (() -> Void)?
    let onDecide: (ApprovalRequest, ApprovalDecision) -> Void

    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: title, isQuiet: true) {
                if let onOpenSession {
                    Button("Open", action: onOpenSession)
                        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                        .accessibilityLabel("Open the session")
                }
            }
            if let approval {
                ScreenPage {
                    ApprovalView(approval: approval, reason: reason, folder: folder)
                        .padding(.top, 12)
                } bottom: {
                    VStack(spacing: 12) {
                        if let problem { ProblemText(problem) }
                        if isStillOpen {
                            ApprovalFoot(
                                approval: approval, work: work, isSending: isSending,
                                onStep: { step in if let decision = step.decision { onDecide(approval, decision) } },
                                onAllChanges: { onDecide(approval, .approveSession) },
                                onStop: onStop
                            )
                        } else {
                            answered
                        }
                    }
                }
            } else {
                ScreenPage {
                    Text("This was already answered.")
                        .type(.headline)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 12)
                } bottom: {
                    Button("Back") { navigator.back() }.buttonStyle(.pill(.outlined))
                }
            }
        }
        .screen()
    }

    private var answered: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("This was already answered. Nothing is left to approve here.")
                .type(.small)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Back") { navigator.back() }.buttonStyle(.pill(.outlined))
        }
    }
}

/// An approval opened from the home screen, without a connection to its session.
struct HomeApprovalScreen: View {
    let sessionID: String
    let approval: ApprovalRequest

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var reason: String?
    @State private var problem: String?

    private var session: SessionSummary? { appState.sessions.first { $0.id == sessionID } }

    /// Still what the session waits for. Unknown counts as open: the Mac has the last word.
    private var isStillOpen: Bool {
        guard let session else { return false }
        guard let need = appState.needs[sessionID] else { return session.isWaiting }
        return need.approval?.id == approval.id
    }

    var body: some View {
        ApprovalScreen(
            title: session?.title ?? "Approval",
            approval: approval,
            work: session?.work,
            reason: reason,
            folder: session?.workspacePath,
            isStillOpen: isStillOpen,
            isSending: appState.submittingApprovalIDs.contains(approval.id),
            problem: problem,
            onOpenSession: session == nil ? nil : { openSession() }
        ) { approval, decision in
            Task {
                problem = await appState.decide(approval, decision)
                guard problem == nil, navigator.path.last == .approval(sessionID: sessionID, approval: approval) else { return }
                navigator.back()
            }
        }
        .task {
            guard let detail = try? await appState.apiClient?.fetchSessionDetail(id: sessionID) else { return }
            reason = Transcript.reason(for: approval, in: detail.messages)
        }
        .task(id: scenePhase) {
            while scenePhase == .active, !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
    }

    private func openSession() {
        guard let session, let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
        navigator.replaceTop(with: .chat(chat))
    }
}

/// An approval opened from its conversation.
struct ChatApprovalScreen: View {
    @ObservedObject var chat: ChatModel
    let approvalID: String

    @EnvironmentObject private var navigator: Navigator
    /// What was on screen when it opened. It stays readable after it was answered elsewhere.
    @State private var shown: ApprovalRequest?
    @State private var problem: String?

    private var current: ApprovalRequest? { chat.socket.pendingApprovals.first { $0.id == approvalID } }

    var body: some View {
        ApprovalScreen(
            title: chat.session.title,
            approval: current ?? shown,
            work: chat.work,
            reason: (current ?? shown).flatMap { Transcript.reason(for: $0, in: chat.socket.messages) },
            folder: chat.session.workspacePath,
            isStillOpen: current != nil,
            isSending: chat.socket.submittingApprovalIDs.contains(approvalID),
            problem: problem,
            onStop: {
                chat.stop()
                leave()
            }
        ) { approval, decision in
            Task {
                problem = nil
                if await chat.decide(approval, decision) {
                    leave()
                } else {
                    problem = chat.socket.lastError ?? "The answer did not arrive. Try again."
                    chat.socket.lastError = nil
                }
            }
        }
        .onAppear { shown = current }
    }

    private func leave() {
        if navigator.path.last == .chatApproval(chat, approvalID: approvalID) { navigator.back() }
    }
}

/// A question it cannot go on without.
struct QuestionScreen: View {
    @ObservedObject var chat: ChatModel
    let questionID: String

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @State private var shown: UserQuestion?
    /// Opened from the home screen the questions arrive with the connection.
    @State private var hasWaited = false

    private var current: UserQuestion? { chat.socket.pendingQuestions.first { $0.id == questionID } }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: chat.session.title, isQuiet: true)
            if let question = current {
                GeometryReader { proxy in
                    ScrollView {
                        QuestionView(
                            question: question,
                            isSending: chat.socket.submittingQuestionIDs.contains(question.id),
                            fillsHeight: true
                        ) { answer in
                            let arrived = await chat.socket.answerQuestion(questionID: question.id, answer: answer)
                            if arrived { leave() }
                            return arrived
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.top, 12)
                        .padding(.bottom, bottomSpace)
                        .frame(minHeight: proxy.size.height)
                        .frame(maxWidth: ScreenWidth.column)
                        .frame(maxWidth: .infinity)
                    }
                    .scrollBounceBehavior(.basedOnSize)
                    .scrollDismissesKeyboard(.interactively)
                }
            } else {
                ScreenPage {
                    Text(hasWaited || shown != nil ? "This was already answered." : "Getting the question")
                        .type(.headline)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 12)
                } bottom: {
                    if hasWaited || shown != nil {
                        Button("Go to the session", action: leave).buttonStyle(.pill(.outlined))
                    }
                }
            }
        }
        .screen()
        .onAppear {
            chat.open()
            shown = current
        }
        .onChange(of: current) { _, question in if let question { shown = question } }
        .task {
            try? await Task.sleep(for: .seconds(6))
            hasWaited = true
        }
    }

    private func leave() {
        if navigator.path.last == .chatQuestion(chat, questionID: questionID) { navigator.back() }
    }
}
