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
    var isLoading = false
    var isSending = false
    var problem: String?
    /// The way to the conversation, from the home screen.
    var onOpenSession: (() -> Void)?
    /// Ends the whole run, where there is a connection to it.
    var onStop: (() -> Void)?
    /// Pictures for a question about work in another app, held in memory only.
    var picture: (String) async -> Data? = { _ in nil }
    /// A newer question for the same step, so this one can't be answered any more.
    var newer: ApprovalRequest?
    var onLookAgain: (ApprovalRequest) -> Void = { _ in }
    let onDecide: (ApprovalRequest, ApprovalDecision) -> Void

    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: title, isQuiet: true) {
                if let onOpenSession {
                    Button(Copy.Screen.labelOpen, action: onOpenSession)
                        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                        .accessibilityLabel(Copy.Screen.labelOpenSession)
                }
            }
            if let approval, let question = ComputerQuestion(approval) {
                computer(approval, question)
            } else if let approval {
                ScreenPage {
                    ApprovalView(approval: approval, reason: reason, folder: folder)
                        .padding(.top, 12)
                } bottom: {
                    VStack(spacing: 12) {
                        if let problem { ProblemText(problem) }
                        if isStillOpen && approval.isHook {
                            HookApprovalRow(approval: approval, work: work, isSending: isSending) { action in
                                if action == .alwaysAllow { onDecide(approval, .approveHook) }
                                else if let decision = action.decision { onDecide(approval, decision) }
                            }
                        } else if isStillOpen {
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
            } else if isLoading {
                ScreenPage {
                    Text(Copy.Screen.labelLoadingApproval) // words: draft
                        .type(.headline)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 12)
                }
            } else {
                ScreenPage {
                    if let problem {
                        ProblemText(problem)
                            .padding(.horizontal, Space.side)
                            .padding(.top, 12)
                    } else {
                        Text(Copy.Screen.labelAlreadyAnswered)
                            .type(.headline)
                            .foregroundStyle(HG.ink)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, Space.side)
                            .padding(.top, 12)
                    }
                } bottom: {
                    Button(Copy.Screen.labelBack) { navigator.back() }.buttonStyle(.pill(.outlined))
                }
            }
        }
        .screen()
        // What shows a window of the Mac stays out of the pictures of the app switcher.
        .hiddenInPictures(approval.flatMap(ComputerQuestion.init) != nil)
    }

    private func computer(_ approval: ApprovalRequest, _ question: ComputerQuestion) -> some View {
        ScreenPage {
            ComputerCard(question: question, load: picture)
                .id(approval.argumentsJSON)
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
        } bottom: {
            VStack(spacing: 12) {
                if let problem { ProblemText(problem) }
                if let newer {
                    Text(Copy.Computer.changed).type(.small).foregroundStyle(HG.ink)
                    Button(Copy.Computer.lookAgain) { onLookAgain(newer) }.buttonStyle(.pill(.filled))
                } else if isStillOpen {
                    ComputerChoices(question: question, isSending: isSending) { onDecide(approval, $0) }
                        .id(approval.id + approval.argumentsJSON)
                    if let onStop {
                        Button(Copy.Computer.stop, .stop, action: onStop).buttonStyle(.quiet(HG.bad, .body))
                    }
                } else {
                    answered
                }
            }
        }
    }

    private var answered: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(Copy.Screen.labelAlreadyAnsweredNothingLeftToApprove)
                .type(.small)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(Copy.Screen.labelBack) { navigator.back() }.buttonStyle(.pill(.outlined))
        }
    }
}

/// An approval opened from the home screen or a notification banner, without a live session socket.
struct HomeApprovalScreen: View {
    let sessionID: String
    let asksID: String
    let initialApproval: ApprovalRequest?
    let requiresFaceID: Bool

    init(sessionID: String, approval: ApprovalRequest, requiresFaceID: Bool = false) {
        self.sessionID = sessionID
        self.asksID = approval.id
        self.initialApproval = approval
        self.requiresFaceID = requiresFaceID
    }

    init(sessionID: String, asksID: String, requiresFaceID: Bool) {
        self.sessionID = sessionID
        self.asksID = asksID
        self.initialApproval = nil
        self.requiresFaceID = requiresFaceID
    }

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var loadedApproval: ApprovalRequest?
    @State private var hasFinishedLoading = false
    @State private var hasConfirmedAnswered = false
    @State private var reason: String?
    @State private var problem: String?
    @State private var armedID: String?
    @State private var isCheckingFace = false
    @State private var decisionTask: Task<Void, Never>?

    private var session: SessionSummary? { appState.sessions.first { $0.id == sessionID } }

    /// A question about another app as it was first looked at.
    private var looked: ApprovalRequest? {
        (initialApproval ?? loadedApproval).flatMap { ComputerQuestion($0) == nil ? nil : $0 }
    }

    private var newer: ApprovalRequest? {
        guard let looked, let now = appState.needs[sessionID]?.approval, now.toolCallID == looked.toolCallID,
              now.id != looked.id || now.argumentsJSON != looked.argumentsJSON else { return nil }
        return now
    }

    private var approval: ApprovalRequest? {
        if let looked { return looked }
        if let pending = appState.needs[sessionID]?.approval, pending.id == asksID {
            return pending
        }
        return loadedApproval ?? initialApproval
    }

    private var route: Route {
        if let initialApproval {
            return .approval(sessionID: sessionID, approval: initialApproval)
        }
        return .approvalByID(sessionID: sessionID, asksID: asksID, requiresFaceID: requiresFaceID)
    }

    /// Still what the session waits for. Unknown counts as open: the Mac has the last word.
    private var isStillOpen: Bool {
        if let need = appState.needs[sessionID] {
            return need.approval?.id == asksID
        }
        if hasConfirmedAnswered { return false }
        guard let session else { return loadedApproval != nil }
        return session.isWaiting
    }

    var body: some View {
        ApprovalScreen(
            title: session?.title ?? Copy.Screen.labelApproval,
            approval: approval,
            work: session?.work,
            reason: reason,
            folder: session?.workspacePath,
            isStillOpen: isStillOpen,
            isLoading: approval == nil && !hasFinishedLoading,
            isSending: isCheckingFace || appState.submittingApprovalIDs.contains(asksID),
            problem: problem,
            onOpenSession: session == nil ? nil : { openSession() },
            picture: { [appState, sessionID] name in
                try? await appState.apiClient?.computerPicture(sessionID: sessionID, name: name)
            },
            newer: newer,
            onLookAgain: { navigator.replaceTop(with: .approval(sessionID: sessionID, approval: $0)) }
        ) { currentApproval, decision in
            guard armedID == currentApproval.id, !isCheckingFace, decisionTask == nil else { return }
            let expectedGeneration = appState.pairingGeneration
            let expectedRoute = route
            decisionTask = Task {
                defer {
                    if !Task.isCancelled {
                        decisionTask = nil
                    }
                }
                problem = nil
                if (requiresFaceID || currentApproval.isHook) && decision != .reject {
                    isCheckingFace = true
                    let checker = FaceCheck(
                        reason: NotificationCopy.faceReason,
                        noPasscode: NotificationCopy.noPasscode,
                        cachesResult: false
                    )
                    let passed: Bool
                    do {
                        passed = try await checker.ask()
                    } catch {
                        if !Task.isCancelled, appState.pairingGeneration == expectedGeneration {
                            isCheckingFace = false
                            problem = error.localizedDescription
                        }
                        return
                    }
                    if !Task.isCancelled {
                        isCheckingFace = false
                    }
                    guard passed,
                          !Task.isCancelled,
                          appState.pairingGeneration == expectedGeneration,
                          navigator.path.last == expectedRoute,
                          isStillOpen else {
                        return
                    }
                }
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      navigator.path.last == expectedRoute,
                      isStillOpen else {
                    return
                }
                problem = await appState.decide(currentApproval, decision, authenticatedHook: currentApproval.isHook)
                guard problem == nil,
                      appState.pairingGeneration == expectedGeneration,
                      navigator.path.last == expectedRoute else {
                    return
                }
                navigator.back()
            }
        }
        .onDisappear {
            cancelPendingDecision()
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            cancelPendingDecision()
        }
        .task(id: "\(sessionID):\(asksID):\(appState.pairingGeneration)") {
            await loadApproval()
        }
        .task(id: approval?.id) {
            armedID = nil
            guard let id = approval?.id else { return }
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armedID = id }
        }
        .task(id: scenePhase) {
            while scenePhase == .active, !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
    }

    private func loadApproval() async {
        guard let client = appState.apiClient else {
            hasFinishedLoading = true
            return
        }
        let expectedGeneration = appState.pairingGeneration
        var lastError: Error?
        var found = initialApproval

        if initialApproval == nil {
            do {
                let pending = try await client.fetchPending()
                guard !Task.isCancelled, appState.pairingGeneration == expectedGeneration else { return }
                if let match = pending.approvals.first(where: { $0.id == asksID && $0.sessionID == sessionID }) {
                    found = match
                    loadedApproval = match
                }
            } catch let error as APIError where error.isUnknownCall {
                // Older helpers fall through to fetchSessionDetail below.
            } catch {
                guard !error.isCancellation else { return }
                lastError = error
            }
        }

        do {
            let detail = try await client.fetchSessionDetail(id: sessionID)
            guard !Task.isCancelled, appState.pairingGeneration == expectedGeneration else { return }
            appState.upsertLocalSession(detail.session)
            if let liveMatch = detail.pendingApprovals.first(where: { $0.id == asksID }) {
                found = liveMatch
                loadedApproval = liveMatch
                appState.setNeed(.approval(liveMatch), sessionID: sessionID)
            } else {
                hasConfirmedAnswered = true
                appState.setNeed(
                    detail.pendingApprovals.first.map(SessionNeed.approval)
                        ?? detail.pendingQuestions.first.map(SessionNeed.question),
                    sessionID: sessionID
                )
            }
            if let found {
                reason = Transcript.reason(for: found, in: detail.messages)
            }
        } catch let error as APIError where error.statusCode == 404 {
            guard appState.pairingGeneration == expectedGeneration else { return }
            hasConfirmedAnswered = true
        } catch {
            guard !error.isCancellation, appState.pairingGeneration == expectedGeneration else { return }
            if found == nil {
                problem = appState.message(for: error) ?? lastError.flatMap { appState.message(for: $0) }
            }
        }

        if appState.pairingGeneration == expectedGeneration {
            hasFinishedLoading = true
        }
    }

    private func cancelPendingDecision() {
        decisionTask?.cancel()
        decisionTask = nil
        isCheckingFace = false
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

    private var current: ApprovalRequest? {
        chat.socket.pendingApprovals.first { $0.id == (shown?.id ?? approvalID) }
    }

    /// A question about another app stays as it was looked at. A newer one is asked for by hand.
    private var computerStanding: ComputerStanding? {
        guard let shown, ComputerQuestion(shown) != nil else { return nil }
        return ComputerStanding(shown: shown, pending: chat.socket.pendingApprovals)
    }

    var body: some View {
        let standing = computerStanding
        let approval = standing == nil ? current ?? shown : shown
        var newer: ApprovalRequest?
        if case let .changed(next) = standing { newer = next }
        return ApprovalScreen(
            title: chat.session.title,
            approval: approval,
            work: chat.work,
            reason: approval.flatMap { Transcript.reason(for: $0, in: chat.socket.messages) },
            folder: chat.session.workspacePath,
            isStillOpen: standing.map { $0 == .open } ?? (current != nil),
            isSending: chat.socket.submittingApprovalIDs.contains(shown?.id ?? approvalID),
            problem: problem,
            onStop: {
                chat.stop()
                leave()
            },
            picture: { await chat.socket.computerPicture($0) },
            newer: newer,
            onLookAgain: { shown = $0 }
        ) { approval, decision in
            Task {
                problem = nil
                if await chat.decide(approval, decision) {
                    leave()
                } else {
                    problem = chat.socket.lastError ?? Copy.Screen.labelCouldnTSendYourDecisionTryAgain
                    chat.socket.lastError = nil
                }
            }
        }
        .onAppear { if shown == nil { shown = current } }
        .onChange(of: current) { _, value in if shown == nil { shown = value } }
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
                    Text(hasWaited || shown != nil ? Copy.Screen.labelAlreadyAnswered : Copy.Screen.labelLoadingQuestion)
                        .type(.headline)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 12)
                } bottom: {
                    if hasWaited || shown != nil {
                        Button(Copy.Screen.labelBack, action: leave).buttonStyle(.pill(.outlined))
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
