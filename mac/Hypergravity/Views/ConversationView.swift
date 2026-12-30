import SwiftUI

/// One session: what was said and done, what it waits for, and the message box.
struct ConversationView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(WindowModel.self) private var window
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.isInFront) private var isInFront
    @Environment(\.scenePhase) private var scenePhase

    let conversation: Conversation
    @AppStorage(NextPrompt.key) private var suggests = true
    @State private var ignoredPrompt: String?
    @ObservedObject var socket: SessionSocket
    let session: SessionSummary

    @State private var end = PageEnd()
    @State private var earlier = TranscriptWindow()
    @State private var completedRefreshTargetKey: String?
    @State private var expandedActivityIDs: Set<String> = []
    @State private var isResettingCare = false
    @State private var resetCareProblem: String?
    @State private var quoting: ChatMessage?
    @State private var showsStartRace = false
    @State private var made = MadeFiles()
    private var voice: VoiceControlsModel { conversation.voice }
    @State private var answerProviderToken: UUID?
    @State private var speechError: String?

    static let column: CGFloat = 720
    /// Something the person wrote, at the right.
    static let ownWidth: CGFloat = 480
    static let defaultVisibleStepCount = 3

    private var isWorking: Bool { socket.agentState.isActive }

    private var appHost: MCPAppHost {
        let conversation = conversation
        return .conversation(client: app.client, sessionID: session.id, mode: session.agentMode, draft: { conversation.draft }, setDraft: { conversation.draft = $0 })
    }

    var body: some View {
        let now = Standing(session, socket, window, app)
        let look = WorkSteps.Look(now.work, isHere: isInFront && scenePhase == .active)
        VStack(spacing: 0) {
            header(now)
            TerminalSetup(terminal: window.terminal, session: session).id(session.id + "TerminalSetup")
            if let work = now.work, let notice = ToolsText.outsideReadNotice(for: work, mode: session.agentMode) {
                TaintBanner(
                    notice: notice,
                    externalNote: session.worker.isLocal ? nil : ToolsText.outsideReadExternalNote,
                    problem: resetCareProblem,
                    isInReach: now.isInReach,
                    isBusy: isResettingCare,
                    onReset: { Task { await resetCare() } },
                    onDismissProblem: { resetCareProblem = nil }
                )
            }
            AgreedStrip(
                agreedWork: conversation.agreed,
                checks: conversation.checks,
                agents: app.agents,
                projectPath: session.copyOf ?? session.workspacePath,
                isInReach: now.isInReach,
                toggleRequest: window.agreedToggleRequest
            )
            if let plan, window.side != .plan || window.openApproval != nil {
                // Here the strip opens the panel at the right, not a list in place.
                Button { window.toggle(.plan) } label: { PlanStrip(progress: plan).allowsHitTesting(false) }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(plan.count.map { Copy.Screen.labelStep("\(plan.title)", "\($0)") } ?? plan.title)
                    .accessibilityHint(Copy.Screen.labelOpensThePlan)
                    .frame(maxWidth: Self.column)
                    .padding(.horizontal, 24)
                    .padding(.top, 14)
                    .frame(maxWidth: .infinity)
                    .overlay(alignment: .bottom) { Rule() }
            }
            transcript(now)
                .modifier(LooksForMadeFiles(session: session, service: app.files?.service, messages: socket.messages.count, isWorking: isWorking, made: $made))
            GuestReplies(socket: socket, sessionID: session.id)
            if let move = session.move, move.moveState.locksWrites || move.moveState == .committed {
                Text(Copy.Places.moved).type(.macNote).padding()
            } else {
                TerminalChoices(terminal: window.terminal, conversation: conversation, session: session).id(session.id + "TerminalChoices")
                foot(now)
                TerminalPane(terminal: window.terminal, conversation: conversation, session: session).id(session.id + "TerminalPane")
            }
        }
        .environment(\.isMacInReach, app.isConnected)
        .onAppear {
            app.hold(conversation)
            conversation.bindReviewEvents()
            voice.updateSystem(.live(client: app.client))
            voice.attachPlaybackListener()
            let socketRef = socket
            answerProviderToken = MacSpeechPlayback.shared.registerAnswerProvider(sessionID: session.id) { [weak socketRef] in
                guard let socketRef else { return nil }
                return VoiceControlsModel.lastAssistantAnswer(in: socketRef.messages)
            }
            window.waits(now.approval)
            window.focus()
        }
        .onChange(of: app.connectionGeneration) { _, _ in
            voice.updateSystem(.live(client: app.client))
        }
        .onDisappear {
            if let token = answerProviderToken {
                MacSpeechPlayback.shared.unregisterAnswerProvider(sessionID: session.id, token: token)
                answerProviderToken = nil
            }
            voice.detach()
            app.letGo(conversation)
        }
        .task(id: session.id) {
            await conversation.loadChanges()
            await conversation.agreed.look()
        }
        // What macOS allows may have changed while the person was in System Settings.
        .task(id: "\(session.id) \(socket.connectionState.isConnected) \(scenePhase == .active)") {
            await socket.loadComputer()
        }
        .task(id: isInFront && scenePhase == .active && window.side == .preview ? session.id + String(app.connectionGeneration) : nil) {
            guard isInFront, scenePhase == .active, window.side == .preview, let client = app.client else { return }
            while !Task.isCancelled {
                do {
                    let status = try await client.fetchPreviewStatus(sessionID: session.id)
                    guard status.isSupported, !Task.isCancelled, window.sessionID == session.id else { return }
                    if let info = status.value {
                        conversation.previewInfo = info
                    }
                } catch { if error.isCancellation { return } }
                try? await Task.sleep(for: .seconds(5))
            }
        }
        .task(id: look) {
            guard look.isDue else { return }
            try? await Task.sleep(for: WorkSteps.glance)
            if !Task.isCancelled { await conversation.steps.look(at: socket.work ?? session.work) }
        }
        // A commit changes them too, and so does work beside this one.
        .onChange(of: now.work?.changes) { _, _ in Task { await conversation.loadChanges() } }
        .onChange(of: now.approval?.id) { _, _ in window.waits(now.approval) }
        .onChange(of: window.answerRequest) { _, _ in end.go(animated: !reduceMotion) }
        .onChange(of: socket.streamRevision) { _, _ in conversation.watchSteps() }
        .onChange(of: socket.messages) { old, new in
            conversation.watchSteps()
            if isInFront, window.side == nil, window.openApproval == nil, !old.isEmpty,
               let latest = new.last, latest.role == .assistant,
               latest.toolCalls.contains(where: { $0.name == "helper" && $0.status == .running }),
               !old.suffix(1).contains(where: { row in
                   row.id == latest.id && row.toolCalls.contains(where: { $0.name == "helper" })
               }) {
                window.openAgentID = nil
                window.open(.agents)
            }
            // Something may have been written to disk, or a sent message may have drained draft comments.
            if finishedChanges(old) != finishedChanges(new) || sentMessages(old) != sentMessages(new) {
                Task { await conversation.loadChanges() }
            }
        }
        .onChange(of: isWorking) { _, new in if !new { Task { await conversation.loadChanges() } } }
        .onChange(of: session.id) { _, _ in
            resetCareProblem = nil
        }
        .onChange(of: now.work?.outsideRead.isEmpty ?? true) { _, isEmpty in
            if isEmpty {
                resetCareProblem = nil
            }
        }
        .sheet(item: Bindable(conversation).sideQuestion) { side in
            if let client = app.client {
                SideQuestionSheet(client: client, sessionID: session.id, question: side.text)
            }
        }
        .sheet(item: $quoting) { message in
            QuoteSheet(message: message) { quote in
                guard message.sessionID == conversation.id else { return }
                conversation.draft = quote.appending(to: conversation.draft)
            }
        }
        .sheet(isPresented: $showsStartRace) {
            StartRaceSheet(
                projectPath: session.effectiveProjectPath,
                initialPrompt: PastedDraft(conversation.draft).said,
                current: session.worker,
                isGitRepo: conversation.changes?.isGitRepo ?? conversation.git.state?.isRepo ?? false
            ) { race in
                if let firstID = race.entries.first?.sessionID, app.session(firstID) != nil {
                    window.show(firstID)
                    window.open(.race)
                }
            }
        }
    }

    private func resetCare() async {
        guard !isResettingCare else { return }
        guard let client = app.client else {
            resetCareProblem = Copy.Tools.updateMac
            return
        }
        isResettingCare = true
        defer { isResettingCare = false }
        switch await ResetCareRunner.run(sessionID: session.id, helper: client) {
        case let .cleared(updated):
            resetCareProblem = nil
            if let updated {
                socket.take(updated)
            } else {
                await socket.refreshHistoryNow()
            }
        case let .unsupported(message):
            resetCareProblem = message
        case let .failed(message):
            if !message.isEmpty { resetCareProblem = message }
        }
    }

    private func finishedChanges(_ messages: [ChatMessage]) -> Int {
        messages.suffix(4).reduce(0) { count, message in
            count + message.toolCalls.filter { $0.status == .completed && !StepWords.isLook($0.name) }.count
        }
    }

    private func sentMessages(_ messages: [ChatMessage]) -> Int {
        messages.reduce(0) { count, message in
            count + ((message.role == .user || message.role == .steer) ? 1 : 0)
        }
    }

    // MARK: - Header

    private func header(_ now: Standing) -> some View {
        let facts = now.work.map(WorkFact.all) ?? []
        let suffix = MultiRepoHeaderText.suffix(
            workerName: app.name(session.worker), fast: session.fast, isInCopy: session.isInCopy,
            repoCount: MultiRepoHeaderText.multiRepoCount(in: now.work) ?? 1)
        return TopBar(height: facts.isEmpty ? (typeSize.isAccessibilitySize ? 60 : 52) : 76) {
            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 0) {
                    SessionHeading(title: session.title, mode: session.agentMode)
                    HStack(spacing: 0) {
                        if session.hasNoProject {
                            Text(MultiRepoHeaderText.alone(workerName: app.name(session.worker), fast: session.fast))
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                        } else if app.supportsProjects {
                            Button {
                                let path = session.effectiveProjectPath
                                if window.isSingle { Desk.shared.showProject(path) } else { window.showProject(path) }
                            } label: {
                                Text(session.workspaceName)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 18))
                            .help(Copy.Project.openProject)
                            .accessibilityHint(Copy.Project.openProject)
                            Text(suffix)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                        } else {
                            Text(session.workspaceName + suffix)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                        }
                    }
                }
                .lineLimit(1)
                .contextMenu { SessionMenu(session: session) }
                .accessibilityElement(children: app.supportsProjects ? .contain : .combine)
                if !facts.isEmpty { FactLine(facts: facts) { window.toggle(WindowModel.Side($0)) } }
                AskedView(socket: socket, isWorking: isWorking, onFinish: { message in
                    conversation.draft = conversation.draft.isEmpty ? message : conversation.draft + "\n\n" + message
                }, onOpen: { point in
                    window.openFile(point.path, point.line.map { FileTarget(line: $0) })
                })
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 4) {
                if isWorking {
                    IconButton(.ask, Copy.Screen.sideQuestion) { conversation.sideQuestion = SideQuestion() }
                }
                SessionPlacesMenu(session: session).id(session.id)
            }
            pages(hasFacts: !facts.isEmpty)
        }
    }

    /// What opens beside or below the conversation: with words where there is room for them.
    private func pages(hasFacts: Bool) -> some View {
        // Once the panel shows one of them, it has the same names at its own top.
        let isShut = window.side == nil || window.openApproval != nil
        let hasChanges = WindowModel.Side.hasChanges(conversation.changes, in: session)
        let terminal = IconButton(.terminal, Copy.Terminal.title, keys: AppCommand.terminal.keys, isActive: window.terminal.visible) { window.terminal.toggle() }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) {
                if isShut {
                    let changes = WindowModel.Side.changes, files = WindowModel.Side.files
                    if hasChanges {
                        // The facts have the numbers already.
                        Button { window.toggle(.changes) } label: { ChangesName(totals: hasFacts ? nil : conversation.changeTotals) }
                            .tip(changes.title(), changes.keys)
                    }
                    Button { window.toggle(.files) } label: { IconLabel(icon: files.icon, title: files.title()) }
                        .tip(files.title(), files.keys)
                }
                terminal.atEdge(.leading)
            }
            .buttonStyle(.macQuiet())
            .fixedSize()
            HStack(spacing: 4) {
                ForEach(isShut ? (hasChanges ? [WindowModel.Side.changes, .files] : [.files]) : [], id: \.self) { side in
                    IconButton(side.icon, side.title(), keys: side.keys) { window.toggle(side) }
                }
                terminal
            }
        }
        .atEdge(.trailing)
    }

    private var plan: PlanProgress? {
        let steps = Standing.plan(session, socket)
        return steps.isEmpty ? nil : PlanProgress(steps: steps, focus: socket.currentFocus, isWorking: isWorking)
    }

    // MARK: - The conversation

    private var items: [TranscriptItem] {
        Transcript.items(
            from: socket.messages,
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            thinkingStartedAt: socket.reasoningStartedAtByMessageID,
            isPending: { socket.pendingApproval(for: $0, inMessageID: $1) != nil || socket.pendingQuestion(for: $0, inMessageID: $1) != nil }
        )
    }

    private struct JumpKey: Equatable {
        let messageID: String?
        let nonce: UInt64
        let itemCount: Int
        let hasHistory: Bool
        let isLoadingHistory: Bool
        let isAttached: Bool
    }

    enum MissingTargetAction: Equatable {
        case wait
        case refresh
        case clear
    }

    static func missingTargetAction(
        connectionState: SocketConnectionState,
        needsManualRetry: Bool,
        isLoadingHistory: Bool,
        hasHistory: Bool,
        hasAttemptedRefresh: Bool,
        hasConnectionError: Bool
    ) -> MissingTargetAction {
        guard connectionState != .disconnected else { return .wait }
        if needsManualRetry { return .wait }
        if hasAttemptedRefresh {
            return hasHistory && !hasConnectionError ? .clear : .wait
        }
        if isLoadingHistory { return .wait }
        return .refresh
    }

    static func shouldPauseFollowing(forTargetIndex index: Int, itemCount: Int) -> Bool {
        guard itemCount > 0 else { return false }
        return index < itemCount - 1
    }

    static func shouldJumpToEndOnMessagesChange(
        targetMessageID: String?,
        isFollowing: Bool,
        oldCount: Int,
        newCount: Int,
        lastRole: MessageRole?
    ) -> Bool {
        targetMessageID == nil && newCount > oldCount && (oldCount > 0 || isFollowing) && lastRole == .user
    }

    static func shouldJumpToEndOnQueuedSteersChange(
        targetMessageID: String?,
        isFollowing: Bool,
        oldCount: Int,
        newCount: Int
    ) -> Bool {
        targetMessageID == nil && newCount > oldCount && (oldCount > 0 || isFollowing)
    }

    static func visibleStepCount(for activity: TranscriptActivity, expandedActivityIDs: Set<String>) -> Int {
        expandedActivityIDs.contains(activity.id)
            ? max(defaultVisibleStepCount, activity.steps.count)
            : defaultVisibleStepCount
    }

    private static func activityIndex(for messageID: String, in items: [TranscriptItem]) -> Int? {
        let stepPrefix = "STEP_\(messageID)_"
        let thoughtID = "THOUGHT_\(messageID)"
        let activityID = "ACTIVITY_\(messageID)"
        let toolsActivityID = "ACTIVITY_\(messageID)_TOOLS"
        return items.firstIndex { item in
            guard case let .activity(activity) = item else { return false }
            if activity.id == activityID || activity.id == toolsActivityID { return true }
            return activity.steps.contains { step in
                step.id.hasPrefix(stepPrefix) || step.thoughts.contains { $0.id == thoughtID }
            }
        }
    }

    static func transcriptItemIndex(
        for messageID: String,
        in items: [TranscriptItem],
        messages: [ChatMessage] = []
    ) -> Int? {
        if let exact = items.firstIndex(where: { $0.id == messageID }) {
            return exact
        }
        if let index = items.firstIndex(where: { item in
            guard case let .activity(activity) = item else { return false }
            return activity.stepID(for: messageID) != nil
        }) { return index }
        if let directActivity = activityIndex(for: messageID, in: items) {
            return directActivity
        }
        // Short assistant remarks whose tool calls are all pending carry no ID in TranscriptItem;
        // walk back through the same assistant run to locate the enclosing activity.
        let visible = messages.filter { $0.role != .tool }
        guard let msgIndex = visible.firstIndex(where: { $0.id == messageID }) else { return nil }
        let message = visible[msgIndex]
        guard message.role == .assistant,
              !message.toolCalls.isEmpty,
              msgIndex + 1 < visible.count,
              visible[msgIndex + 1].role == .assistant,
              !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        var back = msgIndex - 1
        while back >= 0 && visible[back].role == .assistant {
            let prev = visible[back]
            if let found = activityIndex(for: prev.id, in: items) {
                return found
            }
            if prev.toolCalls.isEmpty && !prev.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                break
            }
            back -= 1
        }
        return nil
    }

    private func openFork(_ id: String, _ point: String?) {
        guard let client = app.client else { return }
        Task {
            do {
                let detail = try await client.fetchSessionDetail(id: id)
                app.cacheSession(detail.session)
                app.refresh()
                if window.isSingle {
                    Desk.shared.show(id)
                } else if window.sessionID == socket.sessionID {
                    window.show(id, messageID: point)
                }
            } catch {
                if !error.isCancellation { socket.lastError = error.localizedDescription }
            }
        }
    }

    private func transcript(_ now: Standing) -> some View {
        let items = items
        let links = ForkLinks.positions(socket.forks, in: items)
        let hidden = earlier.hidden(of: items.count)
        let latestHandOverID = HandOverTranscriptMeta.latestHandOverMessageID(in: socket.messages)
        let jumpKey = JumpKey(
            messageID: window.targetMessageID,
            nonce: window.targetMessageNonce,
            itemCount: items.count,
            hasHistory: socket.hasHistory,
            isLoadingHistory: socket.isLoadingHistory,
            isAttached: socket.connectionState != .disconnected
        )
        return ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    ForkLinks(links: links[""], open: openFork)
                    if hidden > 0 {
                        EarlierMessages(count: hidden) {
                            end.keepPlace()
                            earlier.showEarlier(of: items.count)
                        }
                    }
                    ForEach(items.dropFirst(hidden)) { item in
                        let visibleSteps: Int = {
                            if case let .activity(activity) = item {
                                return Self.visibleStepCount(for: activity, expandedActivityIDs: expandedActivityIDs)
                            }
                            return Self.defaultVisibleStepCount
                        }()
                        TranscriptItemView(
                            sessionID: session.id,
                            socket: socket,
                            writable: session.isWritableHere,
                            openFork: openFork,
                            item: item,
                            quote: { quoting = $0 },
                            seconds: conversation.seconds,
                            visibleStepCount: visibleSteps,
                            handover: now.work?.handover,
                            latestHandOverID: latestHandOverID,
                            agents: app.agents,
                            isLastAnswer: item.id == lastAnswerID
                        )
                        .id(item.id)
                        ForkLinks(links: links[item.id], open: openFork)
                        if case let .activity(activity) = item {
                            let calls = activity.steps.flatMap { step in (step.tools + step.subAgents.flatMap(\.tools)).map(\.id) }
                            let done = socket.computer.steps(of: calls)
                            if !done.isEmpty { ComputerStepLines(steps: done, socket: socket) }
                        }
                    }
                    if let first = socket.saidFirst { SentMessage(message: first, maxWidth: Self.ownWidth) }
                    // While it works they would only be on the move.
                    if !made.shown.isEmpty, !isWorking, let files = app.files { WhatWasMade(made: made, session: session, files: files) }
                    WaitingMessages(socket: socket)
                    // The buttons for both stand in the row above the message box.
                    if let approval = now.approval, window.openApproval != approval.id, let question = ComputerQuestion(approval) {
                        ComputerCard(approval: approval, question: question, socket: socket) { decision in
                            Task { await app.decide(approval, decision) }
                        }
                        .id(approval.id)
                    } else if let approval = now.approval, window.openApproval != approval.id {
                        VStack(alignment: .leading, spacing: 6) {
                            if let work = now.work, let firstSource = work.outsideRead.first {
                                ApprovalTaintLine(
                                    line: ApprovalTaintText.line(source: firstSource, action: ApprovalText(approval).line),
                                    isDisabled: !now.isInReach || isResettingCare,
                                    onReset: { Task { await resetCare() } }
                                )
                            }
                            ApprovalBox(approval: approval, folder: session.workspacePath, isInSight: inSight(approval.id)) { window.look(at: approval) }
                        }
                    }
                    // It is answered above the message box. Here it is only noted.
                    if let question = now.question {
                        if now.row != nil {
                            HStack(spacing: 10) {
                                StatusMark(kind: .waiting, size: 12)
                                Text(Copy.Screen.labelWaitingForYourAnswer)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityElement(children: .combine)
                        } else {
                            QuestionForm(question: question, draft: conversation.answer, focusRequest: window.answerRequest)
                                .disabled(now.sending != nil)
                                .padding(.top, 8)
                        }
                    }
                    ForEach(Array(socket.queuedSteers.enumerated()), id: \.element.id) { index, steer in
                        if let worker = steer.worker { Text(verbatim: worker.chip).type(Sized.note) }
                        let place = steer.paused ? Copy.Screen.labelPausedMessage
                                : index == 0 ? Copy.Screen.labelNextInQueue : Copy.Screen.labelNumberInQueue("\(index + 1)")
                        QueuedMessage(
                            text: steer.content,
                            pictureCount: steer.imageDataURLs.count,
                            attachments: steer.attachments,
                            audio: steer.audioClips,
                            place: place,
                            position: QueuePosition(socket: socket, item: steer, place: place),
                            isBusy: socket.cancellingSteerIDs.contains(steer.id),
                            canChange: steer.canChange && steer.mode == .queue,
                            onChange: { original, content in
                                await socket.changeSteer(steer, original: original, content: content)
                            },
                            onRecover: { conversation.draft = QueueEdit.keeping($0, in: conversation.draft) },
                            // Taking it back keeps the words: they return to the box if it is free.
                            onRemove: { Task {
                                if await socket.cancelSteer(steerID: steer.id), conversation.draft.isEmpty {
                                    conversation.draft = await socket.again(steer)
                                }
                            } }
                        )
                    }
                }
                .frame(maxWidth: Self.column)
                .padding(.horizontal, 24)
                .padding(.top, 24)
                .padding(.bottom, 35)
                .frame(maxWidth: .infinity)
                .standsAt(end)
            }
            .keeps(end)
            .environment(\.pictureFolder, session.workspacePath)
            .environment(\.inlineImageLoader, app.files.map { WorkspaceImages.loader($0.service, sessionID: session.id) })
            .environment(\.mcpAppHost, appHost)
            .environment(\.putBackStep) { [socket] id in Task { await socket.putBack(id) } }
            .environment(\.openAskedSession) { id in
                if NSEvent.modifierFlags.contains(.command) {
                    openFork(id, nil)
                } else {
                    window.openAgent(id)
                }
            }
            .environment(\.openAgentsPanel) { id in
                if let id { window.openAgent(id) } else { window.open(.agents) }
            }
            .background {
                if !isBlank, !items.isEmpty || socket.firstWords != nil {
                    HoleBehind(
                        begins: socket.firstWords != nil,
                        isRead: now.approval != nil || now.question != nil || HoleBehind.isRead(items, said: socket.saidFirst)
                    )
                }
            }
            .onChange(of: items.count, initial: true) { _, count in earlier.changed(count: count, isAtEnd: end.isAtEnd) }
            .onChange(of: socket.messages.count) { old, new in
                if Self.shouldJumpToEndOnMessagesChange(
                    targetMessageID: window.targetMessageID,
                    isFollowing: end.isFollowing,
                    oldCount: old,
                    newCount: new,
                    lastRole: socket.messages.last?.role
                ) {
                    end.go(animated: false)
                }
            }
            .onChange(of: socket.queuedSteers.count) { old, new in
                if Self.shouldJumpToEndOnQueuedSteersChange(
                    targetMessageID: window.targetMessageID,
                    isFollowing: end.isFollowing,
                    oldCount: old,
                    newCount: new
                ) {
                    end.go(animated: false)
                }
            }
            .task(id: jumpKey) {
                await jumpToTargetMessage(in: items, proxy: proxy)
            }
            .overlay(alignment: .bottom) {
                if !end.isAtEnd, !items.isEmpty {
                    RoundButton(.toEnd, Copy.Screen.labelGoToEnd, isFilled: false) { end.go(animated: !reduceMotion) }
                        // On a strip of its own, so that it never lies on a line of the text.
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background { HG.background.allowsHitTesting(false) }
                        .overlay(alignment: .top) { Rule().allowsHitTesting(false) }
                }
            }
            .overlay {
                if isBlank { BlankSession(session: session, conversation: conversation) } else if items.isEmpty, !socket.hasHistory {
                    if let error = socket.connectionError {
                        VStack(spacing: 12) {
                            Text(error.localizedDescription).type(.macBody).foregroundStyle(HG.muted)
                            Button(Copy.Screen.labelTryAgain) { socket.reconnectNow() }
                                .buttonStyle(.macQuiet(HG.accentText))
                        }.padding(24)
                    } else if socket.saidFirst == nil {
                        OpeningSession(step: socket.connectionState.isConnected ? .history : .connecting)
                    }
                }
            }
        }
    }

    private func jumpToTargetMessage(in items: [TranscriptItem], proxy: ScrollViewProxy) async {
        guard let targetID = window.targetMessageID else {
            completedRefreshTargetKey = nil
            return
        }
        let nonce = window.targetMessageNonce
        let refreshKey = "\(nonce):\(targetID)"
        guard let index = Self.transcriptItemIndex(for: targetID, in: items, messages: socket.messages) else {
            let action = Self.missingTargetAction(
                connectionState: socket.connectionState,
                needsManualRetry: socket.needsManualRetry,
                isLoadingHistory: socket.isLoadingHistory,
                hasHistory: socket.hasHistory,
                hasAttemptedRefresh: completedRefreshTargetKey == refreshKey,
                hasConnectionError: socket.connectionError != nil
            )
            switch action {
            case .wait:
                return
            case .clear:
                window.clearTargetMessage(ifMatching: targetID, nonce: nonce)
                completedRefreshTargetKey = nil
                return
            case .refresh:
                await socket.refreshHistoryNow()
                guard !Task.isCancelled,
                      window.targetMessageID == targetID,
                      window.targetMessageNonce == nonce else {
                    return
                }
                completedRefreshTargetKey = refreshKey
                let refreshedItems = self.items
                if let refreshedIndex = Self.transcriptItemIndex(for: targetID, in: refreshedItems, messages: socket.messages) {
                    await revealAndScroll(
                        targetID: targetID,
                        nonce: nonce,
                        index: refreshedIndex,
                        in: refreshedItems,
                        proxy: proxy
                    )
                } else if socket.hasHistory && socket.connectionError == nil {
                    window.clearTargetMessage(ifMatching: targetID, nonce: nonce)
                    completedRefreshTargetKey = nil
                }
                return
            }
        }
        await revealAndScroll(targetID: targetID, nonce: nonce, index: index, in: items, proxy: proxy)
    }

    private func revealAndScroll(
        targetID: String,
        nonce: UInt64,
        index: Int,
        in items: [TranscriptItem],
        proxy: ScrollViewProxy
    ) async {
        let item = items[index]
        let targetItemID: String
        if case let .activity(activity) = item {
            targetItemID = activity.stepID(for: targetID) ?? item.id
        } else {
            targetItemID = item.id
        }
        let pauses = Self.shouldPauseFollowing(forTargetIndex: index, itemCount: items.count)
        if pauses {
            end.pauseFollowing()
        }
        if case let .activity(activity) = item, activity.steps.count > Self.defaultVisibleStepCount {
            expandedActivityIDs.insert(activity.id)
        }
        earlier.reveal(index: index, of: items.count)
        // Let SwiftUI lay out newly revealed earlier items or expanded steps before jumping.
        await Task.yield()
        try? await Task.sleep(for: .milliseconds(40))
        guard !Task.isCancelled,
              window.targetMessageID == targetID,
              window.targetMessageNonce == nonce else {
            return
        }
        proxy.scrollTo(targetItemID, anchor: pauses ? .center : .bottom)
        window.clearTargetMessage(ifMatching: targetID, nonce: nonce)
        completedRefreshTargetKey = nil
    }

    /// Nothing was said in it yet. Before the Mac has answered, only its count of messages tells.
    private var isBlank: Bool {
        guard socket.messages.isEmpty, socket.queuedSteers.isEmpty, socket.forks?.isEmpty != false,
              socket.waiting.isEmpty, socket.firstWords == nil, !isWorking else { return false }
        return socket.hasHistory
    }

    private func inSight(_ id: String) -> Binding<Bool> {
        Binding(get: { window.boxInSight == id }, set: { window.box(of: id, isInSight: $0) })
    }

    /// First where it stands in the conversation. At its end already, or too long for that, it
    /// opens at the right.
    private func look(at approval: ApprovalRequest) {
        if !end.isAtEnd, ApprovalBox.fits(approval) {
            end.go(animated: !reduceMotion)
        } else {
            window.look(at: approval)
        }
    }

    // MARK: - Below it

    private func foot(_ now: Standing) -> some View {
        let pendingComments = conversation.pendingComments
        return VStack(alignment: .leading, spacing: 12) {
            if let connection { connection }
            if session.worker.isLocal { ModelNotice() }
            let news = app.news.map { SessionSocket.Notice(text: $0, isProblem: false) }
            if let notice = app.problem.map({ SessionSocket.Notice(text: $0) }) ?? socket.notice ?? news {
                ProblemLine(text: notice.text, isProblem: notice.isProblem) {
                    socket.putAwayNotice()
                    (app.problem, app.news) = (nil, nil)
                }
            }
            if let speechError {
                ProblemLine(text: speechError) { self.speechError = nil }
            }
            ComputerStrip(socket: socket).padding(.horizontal, 4)
            NextStep(now: now, session: session, conversation: conversation, steps: conversation.steps, answer: conversation.answer, onLook: look)
                .padding(.horizontal, 4)
                .padding(.bottom, -4)
            if !pendingComments.isEmpty {
                PendingCommentsStrip(comments: pendingComments) { first in
                    window.openChanges(at: first.path, line: first.line, side: first.side)
                }
                .padding(.horizontal, 4)
            }
            if let files = app.files {
                let env = files.env(.session(session.id))
                RunNotices(files: files, place: .session(session.id)) { path in window.openFile(path) }.padding(.horizontal, 4)
                if let byHand = now.work?.byHand, byHand.contains(where: { !$0.isEmpty }) {
                    ByHandLine(paths: byHand).padding(.horizontal, 4)
                }
                if let secret = socket.secret { SecretCard(secret: secret, env: env) { socket.secret = nil }.id(secret.id) }
                KeyNotice(text: Bindable(conversation).draft, keys: window.keys, env: env) { send(now: false) }.padding(.horizontal, 4)
            }
            if let client = app.client {
                ComposerReferences(client: client, session: session, draft: Bindable(conversation).draft, socket: socket,
                                   commands: ["/model", "/diff", "/read", "/stop", "/term", "/side"]
                                    + AgentMode.offered(bypass: app.status?.bypassModes == true && session.isWritableHere).map { "/mode " + $0.word })
                    .id(session.id)
            }
            QuoteLinks(text: conversation.draft, socket: socket) { window.setTargetMessage($0) }
            box(now)
                .modifier(SnippetMenu(client: app.client, text: PastedDraft(conversation.draft).said))
                .looksForKeys(in: conversation.draft, window.keys)
                .task(id: isWorking) { app.files?.runChanged(in: .session(session.id), isWorking: isWorking) }
            if isSteering {
                Text(Copy.Screen.labelReturnQueuesThisSteerNowInterruptsThe)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .padding(.horizontal, 4)
                    .padding(.top, -4)
            }
        }
        .frame(maxWidth: Self.column)
        .padding(.horizontal, 24)
        .padding(.top, 8)
        .padding(.bottom, isSteering ? 10 : 24)
        .frame(maxWidth: .infinity)
    }

    private var connection: AnyView? {
        if let notice = HelperNotice(app.supervisor.state) { return AnyView(NoticeView(notice: notice)) }
        guard app.hasSessions, !app.isConnected || socket.needsManualRetry else { return nil }
        return AnyView(
            HStack(spacing: 12) {
                StatusMark(kind: .working, size: 14)
                Text(Copy.Screen.labelReconnectingToHypergravityYourConversationIsSafe)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, 4)
        )
    }

    private var acceptsAudio: Bool { session.worker.acceptsAudio(agents: app.agents, models: app.models) }

    private var dictationSource: DictationSource {
        .session(
            sessionID: session.id,
            changedPaths: conversation.changes?.files.map(\.path) ?? [],
            branch: conversation.changes?.branch ?? session.branch,
            workspaceName: session.workspaceName
        )
    }

    private var lastAnswerID: String? {
        socket.messages.last { $0.role == .assistant && !$0.content.isEmpty }?.id
    }

    private var isSteering: Bool { isWorking && conversation.hasDraft && socket.connectionState.isConnected && socket.waiting.isEmpty }

    private func box(_ now: Standing) -> some View {
        @Bindable var conversation = conversation
        // There is one filled button on the page, and the next step comes first.
        let isFilled = now.row?.filled == nil
        let canSendNow = !conversation.sendingDraft && !HelperSelection.needsTask(conversation.draft) && voice.canSend(
            hasTextOrImages: conversation.hasDraft,
            isConnected: socket.connectionState.isConnected || (conversation.pictures.isEmpty && conversation.pins.isEmpty && voice.state.attachedClip == nil),
            agentID: session.agentID,
            acceptsAudio: acceptsAudio
        )
        let last = socket.messages.last
        let hint = suggests && conversation.draft.isEmpty && ignoredPrompt != last?.id &&
            conversation.pictures.isEmpty && conversation.pins.isEmpty && voice.state.attachedClip == nil
            ? NextPrompt.make(message: last, work: now.work, plan: Standing.plan(session, socket),
                              busy: isWorking || now.approval != nil || now.question != nil) : nil
        return MessageBox(
            prompt: ChoiceWords.prompt(isWorking: isWorking, isWaiting: now.approval != nil || now.question != nil),
            text: socket.firstWords.inBox($conversation.draft),
            pictures: socket.firstWords.inBox($conversation.pictures),
            folder: session.workspacePath,
            copyOf: session.copyOf,
            seesPictures: session.worker.seesPictures(models: app.chooserModels),
            recall: conversation.recall,
            suggestion: hint, dismissSuggestion: { ignoredPrompt = last?.id },
            focusRequest: window.focusRequest,
            pins: $conversation.pins,
            voice: voice,
            voiceSource: dictationSource,
            acceptsAudio: acceptsAudio,
            isImportedPhoneSession: session.isImportedPhone,
            documents: app.takesDocuments,
            allowsHelpers: !isWorking && session.helperOf == nil,
            helperLead: .init(worker: session.worker, effort: session.reasoningEffort, mode: session.agentMode),
            coming: isWorking ? nil : ComingMessage(in: session),
            onSend: { send(now: false) }
        ) {
            ModeChoice(
                computer: socket,
                mode: session.agentMode,
                bypassModes: app.status?.bypassModes == true && session.isWritableHere,
                agent: session.worker.modeAgent(in: app.agents),
                approvesFiles: value(\.autoApprove) { SessionChanges(approvesEverything: $0) },
                sandbox: value(\.sandboxPolicy) { SessionChanges(sandbox: $0) }
            ) { mode in
                if mode != session.agentMode { change(SessionChanges(mode: mode)) }
            }
            // Two answers need the room while it works, and nothing else can change then.
            if !isSteering {
                let isGitRepo = conversation.changes?.isGitRepo ?? conversation.git.state?.isRepo ?? false
                WorkerChoice(
                    worker: session.worker,
                    isWorking: isWorking,
                    effort: value(\.reasoningEffort) { SessionChanges(effort: $0) },
                    context: value(\.contextLength) { SessionChanges(context: $0) },
                    isFast: value(\.fast) { SessionChanges(fast: $0) },
                    isGitRepo: isGitRepo,
                    onCleanHandOver: app.workersSupported ? { chosen in
                        Task { await app.cleanHandOver(sessionID: session.id, to: chosen, conversation: conversation) }
                    } : nil,
                    onStartRace: app.workersSupported ? {
                        showsStartRace = true
                    } : nil
                ) { change(SessionChanges(worker: $0)) }
                SessionFolder(session: session) { Task { await app.makeProject(of: session.id) } } onChange: { change(SessionChanges(folder: $0)) }
                    .layoutPriority(-1)
            }
        } actions: {
            if session.agentID == Worker.local, let client = app.client, socket.connectionState.isConnected {
                ConversationMeter(client: client, session: session, working: isWorking, messages: socket.messages.count)
                    .id(session.id + session.modelID)
            }
            if isSteering {
                Button(Copy.Screen.labelSteerNow) { send(now: true) }
                    .buttonStyle(.macPill(isFilled: false))
                    .disabled(!canSendNow)
            }
            let button = MessageButton(row: now.row, hasDraft: conversation.hasDraft, canSteer: isSteering)
            SendButton(
                does: button, keys: (button == .stop ? AppCommand.stop : .send).keys, isFilled: isFilled,
                isForTonight: WindowModel.isTonight(conversation.draft)
            ) {
                if button == .stop {
                    window.take(Work.Step(.stop, Copy.Row.stop), now, in: conversation, app)
                } else {
                    send(now: false)
                }
            }
            .contextMenu {
                if app.night != nil, button == .send {
                    Button(Copy.Night.queueForTonight, sign: .moon) { window.queueTonight(app) }.disabled(!canSendNow)
                }
            }
            .disabled(button == .stop ? !now.isInReach || now.sending != nil : !canSendNow)
        }
    }

    private func send(now: Bool) { window.send(now: now, app) }

    private func change(_ change: SessionChanges) { app.choose(session.id, change) }

    private func value<Value>(_ path: KeyPath<SessionSummary, Value>, _ request: @escaping (Value) -> SessionChanges) -> Binding<Value> {
        Binding(get: { session[keyPath: path] }, set: { change(request($0)) })
    }
}

/// Quiet banner shown while `work.outsideRead` is non-empty, with a confirmed Reset care action.
private struct TaintBanner: View {
    @Environment(\.dynamicTypeSize) private var typeSize

    let notice: String
    let externalNote: String?
    let problem: String?
    let isInReach: Bool
    let isBusy: Bool
    let onReset: () -> Void
    let onDismissProblem: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
            layout {
                VStack(alignment: .leading, spacing: 2) {
                    Text(notice)
                        .type(Sized.note)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                    if let externalNote {
                        Text(externalNote)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                Button(Copy.Tools.resetCare, action: onReset)
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .disabled(!isInReach || isBusy)
                    .fixedSize()
            }
            if let problem, !problem.isEmpty {
                ProblemLine(text: problem, onClose: onDismissProblem)
            }
        }
        .padding(.vertical, 8)
        .frame(maxWidth: ConversationView.column)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

/// Short warning above an approval box when external text tainted the session.
private struct ApprovalTaintLine: View {
    @Environment(\.dynamicTypeSize) private var typeSize

    let line: String
    let isDisabled: Bool
    let onReset: () -> Void

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
        layout {
            Text.marked(line, code: Sized.mono, HG.muted)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(Copy.Tools.resetCare, action: onReset)
                .buttonStyle(.macQuiet(HG.muted, .macNote, height: 28))
                .disabled(isDisabled)
                .fixedSize()
        }
        .padding(.horizontal, 4)
    }
}

/// Pinned summary and inline editor for the agreed goal, decisions, boundaries, checks, and failed tries.
private struct AgreedStrip: View {
    @ObservedObject var agreedWork: AgreedWork
    @ObservedObject var checks: ChecksWork
    let agents: [AgentInfo]
    let projectPath: String
    let isInReach: Bool
    var toggleRequest: Int = 0

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isExpanded = false
    @State private var draft: AgreedDraft?

    var body: some View {
        VStack(spacing: 0) {
            // Nothing agreed, nothing shown: the key and the menu open it to write one down.
            if !agreedWork.isUnsupported, let agreed = agreedWork.agreed, isExpanded || !agreed.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    collapsedBar(agreed)
                    if isExpanded, draft != nil {
                        editor(agreed)
                    }
                }
                .frame(maxWidth: ConversationView.column)
                .padding(.horizontal, 24)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .bottom) { Rule() }
            }
        }
        .onChange(of: toggleRequest) { _, _ in
            guard !agreedWork.isUnsupported, let agreed = agreedWork.agreed, isExpanded || isInReach else { return }
            toggle(agreed)
        }
    }

    private func collapsedBar(_ agreed: Agreed) -> some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
        let summary = AgreedSummary.line(for: agreed)
        return layout {
            Button { toggle(agreed) } label: {
                let textLayout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                    : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 8))
                textLayout {
                    Text(Copy.Agreed.label)
                        .type(Sized.note)
                        .foregroundStyle(HG.ink)
                        .fixedSize()
                    Text(summary)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                        .truncationMode(.tail)
                        .fixedSize(horizontal: false, vertical: typeSize.isAccessibilitySize)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .buttonStyle(.row)
            .disabled(!isExpanded && !isInReach)
            .accessibilityElement(children: .combine)
            .accessibilityHint(isExpanded ? Copy.Asked.closes : Copy.Asked.opens)

            IconButton(isExpanded ? .close : .edit, isExpanded ? Copy.Agreed.hide : Copy.Agreed.edit, size: Sized.iconSmall) { toggle(agreed) }
                .disabled(!isExpanded && !isInReach)
        }
        .padding(.vertical, 6)
    }

    private func editor(_ agreed: Agreed) -> some View {
        let listedChecks = checks.list?.checks ?? []
        let usesListed = !listedChecks.isEmpty
        let hasChanges = draft?.hasChanges(usingListedChecks: usesListed) == true
        let hasConflict = draft?.hasConflict(with: agreed) == true
        let actionLayout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(spacing: 16))
        return VStack(alignment: .leading, spacing: 12) {
            field(Copy.Agreed.goal, text: draftBinding(\.goal), lines: 1...6, placeholder: Copy.Agreed.empty)
            field(Copy.Agreed.decisions, text: draftBinding(\.decisionsText), lines: 2...6, placeholder: Copy.Agreed.decisionsPlaceholder)
            field(Copy.Agreed.boundaries, text: draftBinding(\.boundariesText), lines: 2...6, placeholder: Copy.Agreed.boundariesPlaceholder)
            checksSection(listedChecks)
            if !agreed.failedTries.isEmpty {
                failedTriesSection(agreed.failedTries, usesListedChecks: usesListed, listedChecks: listedChecks)
            }
            if let problem = agreedWork.problem {
                WorkProblem(text: problem)
            } else if hasConflict {
                WorkProblem(text: Copy.Agreed.conflict)
            }
            actionLayout {
                Button(agreedWork.isSaving ? Copy.Agreed.saving : Copy.Agreed.save) {
                    save(usingListedChecks: usesListed)
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!isInReach || agreedWork.isSaving || !hasChanges || hasConflict)

                if agreedWork.problem != nil || hasConflict {
                    Button(Copy.Agreed.reload, .refresh) {
                        Task {
                            await agreedWork.look()
                            if agreedWork.problem == nil, let refreshed = agreedWork.agreed {
                                draft = AgreedDraft(refreshed)
                            }
                        }
                    }
                    .plainButton(HG.muted)
                    .disabled(!isInReach || agreedWork.isSaving)
                }

                Button(Copy.Agreed.cancel) {
                    agreedWork.problem = nil
                    draft = nil
                    isExpanded = false
                }
                .plainButton(HG.muted)
                .disabled(agreedWork.isSaving)
            }
        }
        .padding(.bottom, 12)
        .padding(.top, 4)
        .task(id: projectPath) {
            if checks.list == nil { await checks.look() }
            if let listed = checks.list?.checks, !listed.isEmpty {
                draft?.syncListedChecks(listed)
            }
        }
        .onChange(of: checks.list) { _, list in
            if let listed = list?.checks, !listed.isEmpty {
                draft?.syncListedChecks(listed)
            }
        }
    }

    private func field(_ label: String, text: Binding<String>, lines: ClosedRange<Int>, placeholder: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).type(Sized.note).foregroundStyle(HG.dim)
            TextField("", text: text, prompt: Text(placeholder).foregroundStyle(HG.dim), axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(lines)
                .type(Sized.row)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .codeSurface()
                .disabled(!isInReach || agreedWork.isSaving)
                .accessibilityLabel(label)
        }
    }

    @ViewBuilder
    private func checksSection(_ listedChecks: [Check]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(Copy.Agreed.checks).type(Sized.note).foregroundStyle(HG.dim)
            if listedChecks.isEmpty {
                TextField("", text: draftBinding(\.checksText), prompt: Text(Copy.Agreed.checksPlaceholder).foregroundStyle(HG.dim), axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...3)
                    .type(Sized.row)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .codeSurface()
                    .disabled(!isInReach || agreedWork.isSaving)
                    .accessibilityLabel(Copy.Agreed.checks)
            } else {
                VStack(spacing: 0) {
                    ForEach(listedChecks) { check in
                        let isOn = draft?.isSelected(check) == true
                        Button {
                            draft?.toggle(check)
                        } label: {
                            HStack(spacing: 10) {
                                ChoiceMark(isOn: isOn, size: 13)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(check.name).type(Sized.note).foregroundStyle(HG.ink)
                                    Text(verbatim: check.words)
                                        .type(.macMonoSmall)
                                        .foregroundStyle(HG.dim)
                                        .lineLimit(1)
                                        .truncationMode(.tail)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            .padding(.vertical, 6)
                            .overlay(alignment: .top) {
                                if check.id != listedChecks.first?.id { Rule() }
                            }
                        }
                        .buttonStyle(.row)
                        .disabled(!isInReach || agreedWork.isSaving)
                        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
                    }
                }
            }
        }
    }

    private func failedTriesSection(_ items: [FailedTry], usesListedChecks: Bool, listedChecks: [Check]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(Copy.Agreed.failed).type(Sized.note).foregroundStyle(HG.dim)
            ForEach(items) { item in
                let agent = item.agentID.isEmpty ? nil : AgentInfo.name(of: item.agentID, in: agents)
                let shownReason = item.summary.isEmpty || item.reason.isEmpty ? nil : item.reason
                let meta = [agent, shownReason, item.files.isEmpty ? nil : item.files.joined(separator: ", ")]
                    .compactMap { $0 }
                    .joined(separator: ", ")
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                    : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
                layout {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(verbatim: item.summary.isEmpty ? item.reason : item.summary)
                            .type(Sized.note)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                        if !meta.isEmpty {
                            Text(verbatim: meta)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    IconButton(.close, Copy.Agreed.clearFailed, size: Sized.iconSmall) {
                        guard let expectedRevision = draft?.baseRevision else { return }
                        Task {
                            let didClear = await agreedWork.clearFailedTry(id: item.id)
                            guard didClear, let refreshed = agreedWork.agreed, let current = draft else { return }
                            draft = current.reconcilingAfterClearFailedTry(
                                refreshed: refreshed,
                                expectedRevision: expectedRevision,
                                usingListedChecks: usesListedChecks,
                                listedChecks: listedChecks
                            )
                        }
                    }
                    .disabled(!isInReach || agreedWork.isSaving)
                }
                .padding(.top, item.id == items.first?.id ? 0 : 6)
                .overlay(alignment: .top) {
                    if item.id != items.first?.id { Rule() }
                }
            }
        }
    }

    private func draftBinding(_ path: WritableKeyPath<AgreedDraft, String>) -> Binding<String> {
        Binding(
            get: { draft?[keyPath: path] ?? "" },
            set: { draft?[keyPath: path] = $0 }
        )
    }

    private func toggle(_ agreed: Agreed) {
        if isExpanded {
            agreedWork.problem = nil
            draft = nil
            isExpanded = false
        } else {
            draft = AgreedDraft(agreed, listedChecks: checks.list?.checks ?? [])
            isExpanded = true
        }
    }

    private func save(usingListedChecks: Bool) {
        guard let current = draft else { return }
        let update = current.update(usingListedChecks: usingListedChecks)
        Task {
            if await agreedWork.save(update) {
                draft = nil
                isExpanded = false
            }
        }
    }
}

/// Quiet row above the message box counting unsent line comments.
private struct PendingCommentsStrip: View {
    let comments: [LineComment]
    let onOpen: (LineComment) -> Void

    var body: some View {
        Button {
            if let first = comments.first { onOpen(first) }
        } label: {
            HStack(spacing: 8) {
                Text(Copy.Changes.commentCount(comments.count))
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                Spacer(minLength: 0)
                Chevron(direction: .forward, width: 5, lineWidth: 1.4)
                    .foregroundStyle(HG.dim)
            }
            .frame(minHeight: 28)
        }
        .buttonStyle(.row)
        .accessibilityHint(Copy.Fact.opensChanges)
    }
}

/// The row above the message box: how it stands and what can be done about it. A view of its
/// own, so that an answer being typed draws this again and not the conversation.
private struct NextStep: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let now: Standing
    let session: SessionSummary
    let conversation: Conversation
    @ObservedObject var steps: WorkSteps
    @ObservedObject var answer: AnswerDraft
    let onLook: (ApprovalRequest) -> Void

    @State private var activeMultiRepoSheet: MultiRepoSheetKind?
    @State private var multiRepoModel: MultiRepoChangesModel?

    var body: some View {
        if let rawRow = now.row {
            let row = FoldedPlanEntries.filteredRow(rawRow, workersSupported: app.workersSupported)
            VStack(alignment: .leading, spacing: 8) {
            WorkRowView(
                row: row,
                running: steps.running ?? now.sending,
                isInReach: now.isInReach,
                subject: now.approval?.id ?? now.question?.id,
                isReady: isReady,
                showsWholeSentence: now.question != nil,
                stopsBelow: MessageButton(row: now.row, hasDraft: conversation.hasDraft) == .stop,
                onOpen: more.map { more in { more() } }, agents: app.agents
            ) { choice in
                switch choice {
                case let .step(step):
                    if step.action == .cleanSwitch {
                        guard app.workersSupported else { return }
                        Task { _ = await conversation.steps.run(.cleanSwitch, work: now.work, agent: step.agentID, model: step.modelID) }
                    } else if step.action == .keepRace || step.action == .removeLoser {
                        window.open(.race)
                    } else if step.action == .splitPlan || step.action == .startGroup || step.action == .landGroup {
                        window.open(.plan)
                    } else if now.work?.isMultiRepo == true,
                              let client = app.client,
                              let sheet = MultiRepoActionRouting.confirmSheet(for: step, in: now.work) {
                        presentMultiRepoSheet(sheet, work: now.work, client: client)
                    } else {
                        window.take(step, now, in: conversation, app)
                    }
                case .look:
                    if let approval = now.approval { onLook(approval) }
                case .others:
                    window.askWho()
                }
            }
            if let question = now.question { answerForm(question) }
            }
            .onChange(of: now.work?.repos) { _, _ in
                multiRepoModel?.syncWork(now.work)
            }
            .sheet(item: $activeMultiRepoSheet) { sheet in
                if let model = multiRepoModel {
                    multiRepoSheetView(sheet, model: model)
                }
            }
        }
    }

    /// The one place a question is answered. Many options scroll.
    @ViewBuilder
    private func answerForm(_ question: UserQuestion) -> some View {
        let form = QuestionForm(question: question, draft: answer, focusRequest: window.answerRequest, isCompact: true)
            .disabled(now.sending != nil)
        if conversation.socket.computer.state?.waitsFor == .permission {
            // It goes on by itself once that is done, so this is the only button that matters.
            Button(Copy.Computer.macSettings) { Outside.openComputerPermission("accessibility") }
                .buttonStyle(.macPill(isFilled: true))
                .accessibilityIdentifier("computer.permission")
        }
        if question.choices.count > 5 {
            ScrollView { form }.frame(height: 240)
        } else {
            form
        }
    }

    private func presentMultiRepoSheet(_ sheet: MultiRepoSheetKind, work: Work?, client: APIClient) {
        let model: MultiRepoChangesModel
        if let existing = multiRepoModel, existing.sessionID == session.id {
            model = existing
        } else {
            let sessionID = session.id
            let socket = conversation.socket
            model = MultiRepoChangesModel(
                sessionID: sessionID,
                client: client,
                initialWorkRepos: work?.repos ?? [],
                refreshWork: { [weak socket] in
                    guard let detail = try? await client.fetchSessionDetail(id: sessionID),
                          let updated = detail.session.work else { return nil }
                    socket?.take(updated)
                    return updated
                }
            )
            multiRepoModel = model
        }
        model.syncWork(work)
        activeMultiRepoSheet = sheet
        Task { await model.load(sessionTitle: session.title) }
    }

    @ViewBuilder
    private func multiRepoSheetView(_ sheet: MultiRepoSheetKind, model: MultiRepoChangesModel) -> some View {
        let onTakeWork: (Work) -> Void = { conversation.socket.take($0) }
        let onRefreshChanges: () -> Void = { Task { await conversation.loadChanges() } }
        switch sheet {
        case .merge:
            MultiRepoMergeConfirmSheet(
                model: model,
                repos: model.repos,
                targetBranch: now.work?.main?.branch ?? "main",
                why: now.work?.why,
                sessionTitle: session.title,
                onTakeWork: onTakeWork,
                onRefreshChanges: onRefreshChanges
            )
        case .push:
            MultiRepoPushConfirmSheet(model: model, onRefreshChanges: {
                if let notice = model.pushNotice { app.news = notice }
                onRefreshChanges()
            })
        case .pullRequests:
            MultiRepoPullRequestsConfirmSheet(
                model: model,
                sessionTitle: session.title,
                onRefreshChanges: onRefreshChanges
            )
        case .undoMerge:
            if let work = now.work {
                MultiRepoUndoMergeConfirmSheet(
                    model: model,
                    work: work,
                    onTakeWork: onTakeWork,
                    onRefreshChanges: onRefreshChanges
                )
            }
        }
    }

    /// Something has to be chosen or typed before it can be sent.
    private func isReady(_ choice: WorkRow.Choice) -> Bool {
        guard choice.action == .answer, let question = now.question else { return true }
        return answer.answer(to: question) != nil
    }

    /// What a click on the sentence shows, where there is more to see than the sentence.
    private var more: (() -> Void)? {
        if let approval = now.approval {
            return window.openApproval == approval.id ? nil : { onLook(approval) }
        }
        guard now.question == nil, let side = now.work?.opens.map(WindowModel.Side.init) else { return nil }
        // It only opens here. What closes it stands at the top of the panel.
        return window.side == side && window.openApproval == nil ? nil : { window.open(side) }
    }
}

/// A session in which nothing was said yet, such as one that was begun on the iPhone or in the
/// terminal.
private struct BlankSession: View {
    let session: SessionSummary
    let conversation: Conversation
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var starters: [FolderStarter] = []

    var body: some View {
        ViewThatFits(in: .vertical) {
            VStack(spacing: 14) {
                BlackHoleView(state: .idle, size: 230, framing: .open, touch: .turnAndRipple, hasSky: true)
                    .leavesFromHere()
                words
                points.padding(.top, 10)
            }
            VStack(spacing: 24) { words; points }
            words
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: starters)
        .task {
            guard !session.hasNoProject else { return }
            starters = StartPage.starters(await app.loadFolderStarters(for: SuggestedFolder(path: session.workspacePath, source: .recent)))
        }
    }

    private var points: some View {
        StartPoints(points: StartPage.points(for: session, starters: starters), text: PastedDraft(conversation.draft).prompt) { point in
            guard case let .write(words) = point.does else { return }
            conversation.draft = PastedDraft(conversation.draft).saying(words)
            window.focus()
        }
        .fixedSize(horizontal: true, vertical: false)
    }

    private var words: some View {
        VStack(spacing: 6) {
            Text(Copy.FirstStart.prompt)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(session.agentMode.explanation(asksForFiles: !session.autoApprove))
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: 420)
    }
}

/// While an existing session is read. A quick one shows nothing, so that nothing flashes.
struct OpeningSession: View {
    var step: OpeningStep = .history

    var body: some View {
        VStack(spacing: 8) {
            OpeningHole(size: 148)
            OpeningLine(step: step)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// Copies the last answer or reads it. It shows under the pointer, and stays while it reads.
private struct AnswerVoice: View {
    let text: String
    let sessionID: String

    @State private var isOver = false
    @State private var problem: String?

    var body: some View {
        let target = MacSpeechPlayback.Target.answer(sessionID: sessionID)
        let isReading = MacSpeechPlayback.shared.isReading(target)
        let isPreparing = MacSpeechPlayback.shared.activeTarget == target && MacSpeechPlayback.shared.isPreparing
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 2) {
                CopyButton(label: Copy.Screen.labelCopyAnswer) { Clipboard.copy(text) }
                ReadAloudButton(title: Copy.Speaking.readAloud, isReading: isReading, isPreparing: isPreparing) {
                    problem = nil
                    if !MacSpeechPlayback.shared.toggleAnswer(text, sessionID: sessionID) {
                        problem = MacSpeechPlayback.shared.error?.message
                    }
                }
            }
            .atEdge(.leading)
            .opacity(isOver || isReading || isPreparing ? 1 : 0)
            if let problem {
                ProblemLine(text: problem) { self.problem = nil }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .onHover { isOver = $0 }
    }
}

/// A message or what was done. Compared by value, so that only the last one is drawn again
/// while it writes.
private struct TranscriptItemView: View {
    @Environment(WindowModel.self) private var window

    let sessionID: String
    let socket: SessionSocket
    let writable: Bool
    let openFork: (String, String?) -> Void
    let item: TranscriptItem
    let quote: (ChatMessage) -> Void
    let seconds: [String: Double]
    var visibleStepCount: Int = ConversationView.defaultVisibleStepCount
    var handover: Work.Handover? = nil
    var latestHandOverID: String? = nil
    var agents: [AgentInfo] = []
    var isLastAnswer = false

    var body: some View {
        switch item {
        case let .message(message) where message.role == .assistant:
            VStack(alignment: .leading, spacing: 4) {
                if let worker = message.worker { Text(verbatim: worker.title).type(Sized.note).foregroundStyle(HG.accentText) }
                MessageText(text: message.content)
                    .equatable()
                if isLastAnswer { AnswerVoice(text: message.content, sessionID: sessionID) }
            }
                .contextMenu {
                    Button(Copy.Screen.quote, sign: .quote) { quote(message) }
                    Button(Copy.Screen.labelCopyAnswer, sign: .copy) { Clipboard.copy(message.content) }
                    Button(Copy.Speaking.readAloud, sign: .speak) {
                        _ = MacSpeechPlayback.shared.toggleAnswer(message.content, sessionID: sessionID)
                    }
                    branchMenu(message)
                }
        case let .message(message):
            if let asked = message.wasAsked, asked.isHandOver {
                HandOverLine(
                    message: message,
                    asked: asked,
                    handover: handover,
                    isLatest: message.id == latestHandOverID,
                    agents: agents
                )
                .contextMenu { branchMenu(message) }
            } else {
                QuoteLinks(text: message.content, socket: socket) { window.setTargetMessage($0) }
                SentMessage(
                    message: message,
                    note: message.role == .steer ? Copy.Screen.labelSentWhileWorking2 : nil,
                    maxWidth: ConversationView.ownWidth
                )
                .contextMenu {
                    Button(Copy.Screen.labelCopyMessage, sign: .copy) { Clipboard.copy(message.content) }
                    Button(Copy.Screen.labelRestoreFilesToBeforeThis2, sign: .undo) { window.ask = .restore(sessionID, before: message.id) }
                    branchMenu(message)
                }
            }
        case let .activity(activity):
            StepList(steps: activity.steps, seconds: seconds, visibleCount: visibleStepCount)
                .contextMenu { ActivityBranches(socket: socket, activity: activity, allowed: writable, open: openFork) }
        }
    }

    private func branchMenu(_ message: ChatMessage) -> some View {
        BranchMenu(socket: socket, messageID: message.id, allowed: writable, open: openFork)
    }
}

/// A file as it can be taken anywhere else, such as into a mail.
private struct FileInHand: ViewModifier {
    let path: String

    func body(content: Content) -> some View {
        content.contextMenu { FileActions(path: path) }.draggable(URL(fileURLWithPath: path))
    }
}

/// The files of a conversation without a project, below its last answer.
private struct WhatWasMade: View {
    @Environment(WindowModel.self) private var window
    let made: MadeFiles
    let session: SessionSummary
    let files: OpenFiles

    var body: some View {
        MadeFilesList(made: made, hold: { FileInHand(path: path($0)) }) { file in
            if file.isFolder { show(file) } else { window.openFile(file.path) }
        } showAll: {
            window.open(.files)
        } head: {
            Button(Copy.Files.showInFinder) { Outside.showInFinder(made.shown.count == 1 ? path(made.shown[0]) : session.workspacePath) }
                .plainButton()
        } action: { file in
            if !file.isFolder {
                Button(Copy.Made.open) { Outside.openInEditor(path(file)) }
                    .plainButton(HG.accentText)
                    .help(Copy.Files.openOutside)
                    .accessibilityLabel(Copy.Files.open(file.name))
            }
        }
    }

    private func path(_ file: FolderFile) -> String { (session.workspacePath as NSString).appendingPathComponent(file.path) }

    private func show(_ folder: FolderFile) {
        window.open(.files)
        Task { await files.tree(.session(session.id)).reveal(folder.path + "/.") }
    }
}

/// The folder of a session: where it is, and what can be done there.
private struct SessionFolder: View {
    let session: SessionSummary
    let onProject: () -> Void
    let onChange: (String) -> Void

    var body: some View {
        ChoiceButton(choice: .folder, title: session.workspaceName + (session.isInCopy ? Copy.Screen.labelCopy2 : ""), short: session.workspaceName, label: Copy.Screen.labelFolder, width: 280) { close in
            // The folder of work without a project comes with its first file.
            let isThere = !session.withoutProject || FileManager.default.fileExists(atPath: session.workspacePath)
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(session.isInCopy ? Copy.Screen.labelSessionCopyOnThisMac : Copy.Screen.labelFolderOnThisMac)
                Text(verbatim: PathWords.short(session.workspacePath))
                    .type(.macMono)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .padding(.vertical, 6)
                if !isThere {
                    Text(Copy.Made.notYet).type(.macNote).foregroundStyle(HG.muted).padding(.bottom, 6)
                }
                Rule()
                VStack(alignment: .leading, spacing: 0) {
                    if isThere {
                        Button(Copy.Screen.labelShowInFinder) {
                            close()
                            Outside.showInFinder(session.workspacePath)
                        }
                        Button(Copy.Screen.labelOpenTerminalHere) {
                            close()
                            Outside.openTerminal(in: session.workspacePath)
                        }
                    }
                    if session.withoutProject {
                        Button(Copy.Made.makeProject) {
                            close()
                            onProject()
                        }
                    }
                    // A copy belongs to its session, so that one stays where it is.
                    if session.copyOf == nil {
                        Button(Copy.Screen.labelChangeFolder) {
                            close()
                            FolderPanel.choose(from: session.workspacePath, onChange)
                        }
                        .disabled(session.isActive)
                    }
                }
                .buttonStyle(.macQuiet(HG.muted, .macRow, height: 32))
            }
        }
    }
}

/// The few words with a slash that the phone knows too.
@MainActor
enum SlashCommand {
    /// `true` when the text was one of them and nothing has to be sent.
    static func run(_ text: String, session: SessionSummary, window: WindowModel, app: AppModel) -> Bool {
        if let side = SideQuestion.command(text) {
            app.conversation(session.id)?.sideQuestion = side
            return true
        }
        let parts = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().split(separator: " ").map(String.init)
        guard let word = parts.first, word.hasPrefix("/"), parts.count <= 2 else { return false }
        switch word {
        case "/term" where parts.count == 1:
            window.terminal.toggle()
        case "/diff" where parts.count == 1:
            window.open(.changes)
        case "/model" where parts.count == 1:
            window.showMac()
        case "/stop" where parts.count == 1:
            guard let conversation = app.conversation(session.id) else { return true }
            Task { await conversation.steps.run(.stop, work: conversation.socket.work ?? session.work) }
        case "/read" where parts.count == 1:
            guard let conversation = app.conversation(session.id) else { return true }
            _ = MacSpeechPlayback.shared.readLastAnswer(
                for: session.id,
                fallbackMessages: conversation.socket.messages
            )
        case "/mode" where parts.count == 2:
            guard let mode = AgentMode.typed(parts[1]), mode != .bypass || app.status?.bypassModes == true && session.isWritableHere else {
                app.problem = Copy.Freely.unknown(String(parts[1]), bypass: app.status?.bypassModes == true && session.isWritableHere)
                return true
            }
            if mode != session.agentMode { app.choose(session.id, SessionChanges(mode: mode)) }
        default:
            return false
        }
        return true
    }
}
