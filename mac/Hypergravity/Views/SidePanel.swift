import AppKit
import SwiftUI

/// One panel at the right: an approval, or a page about the work of the session.
struct SidePanel: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    @ObservedObject var steps: WorkSteps
    let session: SessionSummary
    /// It stands where the conversation was.
    let covers: Bool
    let width: CGFloat
    let widest: CGFloat
    let onWidth: (CGFloat) -> Void

    private var approval: ApprovalRequest? {
        guard let id = window.openApproval else { return nil }
        return socket.pendingApprovals.first { $0.id == id } ?? app.approvals.first { $0.id == id }
    }

    var body: some View {
        let now = Standing(session, socket, window, app)
        let agentEntries = AgentsPanelView.collectCached(
            from: socket.messages,
            parentAgentID: session.agentID,
            parentIsActive: socket.agentState.isActive
        )
        VStack(spacing: 0) {
            if let approval, let question = ComputerQuestion(approval) {
                bar { Text(Copy.List.needsYou).type(.macRow).foregroundStyle(HG.muted).lineLimit(1) }
                ScrollView {
                    ComputerCard(approval: approval, question: question, socket: socket) { decision in
                        Task { await app.decide(approval, decision) }
                    }
                    .padding(20)
                }
                .id(approval.id)
            } else if let approval {
                bar { Text(Copy.List.needsYou).type(.macRow).foregroundStyle(HG.muted).lineLimit(1) }
                ScrollView {
                    ApprovalView(approval: approval, reason: Transcript.reason(for: approval, in: socket.messages), folder: session.workspacePath)
                        .padding(.vertical, 20)
                }
                .id(approval.id)
                foot(approval, now)
            } else {
                bar { tabs(now, agentEntries: agentEntries) }
                page(now, agentEntries: agentEntries)
            }
        }
        .frame(maxHeight: .infinity, alignment: .top)
        .background(HG.background)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Screen.labelSidePanel)
        // A newer question for the same step takes the place of the one that was open.
        .onChange(of: socket.pendingApprovals) { old, new in
            guard let open = window.openApproval, let shown = old.first(where: { $0.id == open }),
                  case let .changed(newer) = ComputerStanding(shown: shown, pending: new), ComputerQuestion(newer) != nil else { return }
            window.look(at: newer)
        }
    }

    private func tabs(_ now: Standing, agentEntries: [AgentsPanelView.Entry]) -> some View {
        let open = window.side ?? .changes
        let requestNumber = now.work?.request?.number ?? conversation.git.state?.pullRequest?.number
        let activeAgents = agentEntries.reduce(0) { $0 + $1.activeCount }
        let hasAgents = !agentEntries.isEmpty || window.openAgentID != nil
        let shown = WindowModel.Side.tabs(
            open: open,
            hasPlan: !Standing.plan(session, socket).isEmpty || now.work?.group != nil,
            hasChecks: now.work?.checks != nil || now.work?.proof?.hasProof == true,
            hasChanges: WindowModel.Side.hasChanges(conversation.changes, in: session),
            hasRequest: requestNumber != nil,
            hasRace: now.work?.race != nil, hasPreview: true,
            hasWorkList: socket.computer.workList != nil,
            hasAgents: hasAgents
        )
        let title = { (side: WindowModel.Side) in
            if side == .agents, activeAgents > 0 {
                return Copy.Helpers.active(activeAgents)
            }
            return side.title(now.work?.main?.branch, requestNumber: requestNumber)
        }
        // Where it gets narrow, only the open page keeps its word.
        return ViewThatFits(in: .horizontal) {
            tabRow(shown, open, words: true, title)
            tabRow(shown, open, words: false, title)
            ScrollView(.horizontal, showsIndicators: false) { tabRow(shown, open, words: false, title) }
        }
    }

    private func tabRow(_ shown: [WindowModel.Side], _ open: WindowModel.Side, words: Bool, _ title: @escaping (WindowModel.Side) -> String) -> some View {
        HStack(spacing: words ? 16 : 4) {
            ForEach(shown, id: \.self) { side in
                let isOpen = side == open
                if words || isOpen {
                    Button { window.open(side) } label: {
                        // Only a very long name is cut. Without the fixed size all would get the same share.
                        IconLabel(icon: side.icon, title: title(side)).frame(maxWidth: 200).fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(.macQuiet(isOpen ? HG.ink : HG.muted, .macRow))
                    .tip(title(side), side.keys)
                    .accessibilityAddTraits(isOpen ? .isSelected : [])
                    .padding(.trailing, words ? 0 : 8)
                } else {
                    IconButton(side.icon, title(side), keys: side.keys) { window.open(side) }
                }
            }
        }
    }

    @ViewBuilder
    private func page(_ now: Standing, agentEntries: [AgentsPanelView.Entry]) -> some View {
        // The window has one filled button. Where the panel covers the conversation, nobody sees
        // the one above the message box.
        let isQuiet = !covers && now.row?.filled != nil
        let elsewhere = covers ? [] : now.row?.actions ?? []
        let take: (Work.Step) -> Void = { window.take($0, now, in: conversation, app) }
        let media = app.client.map { ProofMediaLoader.mac(client: $0, sessionID: session.id) }
        switch window.side ?? .changes {
        case .changes:
            ChangeRange(session: session, client: app.client) {
                if now.work?.isMultiRepo == true, let client = app.client {
                    let sessionID = session.id
                    let currentSocket = socket
                    MultiRepoChangesView(
                        model: MultiRepoChangesModel(
                            sessionID: sessionID,
                            client: client,
                            initialWorkRepos: now.work?.repos ?? [],
                            refreshWork: { [weak currentSocket] in
                                guard let detail = try? await client.fetchSessionDetail(id: sessionID),
                                      let updated = detail.session.work else { return nil }
                                currentSocket?.take(updated)
                                return updated
                            }
                        ),
                        session: session,
                        conversation: conversation,
                        work: now.work,
                        isQuiet: isQuiet,
                        width: width,
                        widest: widest,
                        onWidth: onWidth,
                        onTakeWork: { socket.take($0) },
                        onRefreshChanges: { Task { await conversation.loadChanges() } }
                    ) {
                        ChangesPage(
                            conversation: conversation, socket: conversation.socket, git: conversation.git, session: session, work: now.work, leftOut: now.work?.changes?.leftOut,
                            isQuiet: isQuiet, width: width, widest: widest, onWidth: onWidth
                        )
                        .id(session.id)
                    }
                    .id(session.id)
                } else {
                    ChangesPage(
                        conversation: conversation, socket: conversation.socket, git: conversation.git, session: session, work: now.work, leftOut: now.work?.changes?.leftOut,
                        isQuiet: isQuiet, width: width, widest: widest, onWidth: onWidth
                    )
                    .id(session.id)
                }
            }.id(session.id)
        case .preview:
            PreviewPage(
                proofContent: { controller in
                    ProofView(
                        proof: controller.proof, status: now.work?.proof,
                        checksHasProof: now.work?.checks?.hasProof ?? false,
                        checksProofStale: now.work?.checks?.proofStale ?? false,
                        isStandalone: true, isUnsupported: controller.isProofUnsupported,
                        isBusy: controller.isCapturingProof || controller.isRecording,
                        problem: controller.proofProblem, isQuiet: isQuiet,
                        loadMedia: media,
                        onSaveBefore: { Task { await controller.captureProof(kind: .before) } },
                        onCapture: { Task { await controller.captureProof(kind: .after) } }
                    )
                },
                conversation: conversation, socket: socket, session: session, isQuiet: isQuiet,
                macAppSecret: app.supervisor.previewSecret,
                onAddPin: { conversation.addPin($0) }, pinsCount: conversation.pins.count + conversation.sendingPins
            )
            .id(session.id)
        case .checks:
            if now.work?.checks == nil, let status = now.work?.proof, status.hasProof, let client = app.client {
                PreviewProofPage(client: client, sessionID: session.id, status: status, media: media)
                    .id(session.id)
            } else if now.work?.isMultiRepo == true, let client = app.client {
                MultiRepoChecksView(
                    model: MultiRepoChecksModel(sessionID: session.id, client: client),
                    checks: conversation.checks,
                    work: now.work,
                    project: session.workspaceName,
                    path: session.copyOf ?? session.workspacePath,
                    isQuiet: isQuiet,
                    elsewhere: elsewhere,
                    running: steps.running,
                    onStep: take
                ) {
                    ChecksView(
                        checks: conversation.checks, work: now.work, project: session.workspaceName, path: session.copyOf ?? session.workspacePath,
                        isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, loadProofMedia: media, onStep: take
                    )
                }
                .id(session.id)
            } else {
                ChecksView(
                    checks: conversation.checks, work: now.work, project: session.workspaceName, path: session.copyOf ?? session.workspacePath,
                    isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, loadProofMedia: media, onStep: take
                )
            }
        case .clash:
            ClashView(
                clash: conversation.clash, work: now.work, ourName: "\(session.title), \(app.name(session.worker))",
                isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, onStep: take
            )
        case .main:
            if let work = now.work {
                if work.isMultiRepo, let client = app.client {
                    let sessionID = session.id
                    let currentSocket = socket
                    MultiRepoMainView(
                        changesModel: MultiRepoChangesModel(
                            sessionID: sessionID,
                            client: client,
                            initialWorkRepos: work.repos ?? [],
                            refreshWork: { [weak currentSocket] in
                                guard let detail = try? await client.fetchSessionDetail(id: sessionID),
                                      let updated = detail.session.work else { return nil }
                                currentSocket?.take(updated)
                                return updated
                            }
                        ),
                        main: conversation.main,
                        work: work,
                        sessionTitle: session.title,
                        path: session.copyOf ?? session.workspacePath,
                        isOwnCopy: session.isInCopy,
                        isQuiet: isQuiet,
                        elsewhere: elsewhere,
                        running: steps.running,
                        onTakeWork: { socket.take($0) },
                        onRefreshChanges: { Task { await conversation.loadChanges() } },
                        onStep: take
                    )
                    .id(session.id)
                } else {
                    MainView(
                        main: conversation.main, work: work, sessionID: session.id,
                        onUndo: { socket.take($0); Task { await conversation.loadChanges() } },
                        path: session.copyOf ?? session.workspacePath, isOwnCopy: session.isInCopy,
                        isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, onStep: take
                    )
                }
            }
        case .plan:
            PlanPage(
                session: session,
                steps: Standing.plan(session, socket),
                isWorking: socket.agentState.isActive,
                groupRef: now.work?.group,
                isGitRepo: conversation.changes?.isGitRepo ?? conversation.git.state?.isRepo ?? false,
                isQuiet: isQuiet
            )
        case .race:
            RacePanelView(
                raceID: now.work?.race?.id,
                session: session,
                isQuiet: isQuiet
            )
        case .workList: ComputerWorkListPage(socket: socket)
        case .agents:
            AgentsPanelView(
                messages: socket.messages,
                parentAgentID: session.agentID,
                parentIsActive: socket.agentState.isActive,
                parentSocket: socket,
                client: app.client,
                selectedID: Bindable(window).openAgentID,
                onOpenInMain: { id in window.show(id) },
                precomputedEntries: agentEntries
            )
            .id(session.id)
        case .files: FilesPage(session: session)
        case .env: EnvSide(session: session)
        case .request:
            if let client = app.client {
                let targetBranch = now.work?.main?.branch ?? conversation.git.state?.mainBranch ?? "main"
                PullRequestPanelView(
                    sessionID: session.id,
                    client: client,
                    work: now.work,
                    git: conversation.git,
                    targetBranch: targetBranch,
                    isQuiet: isQuiet,
                    isConnected: app.isConnected,
                    onOpenChanges: { path, line in window.openChanges(at: path, line: line) },
                    onOpenURL: { Outside.open($0) }
                )
                .id(session.id)
            } else {
                Text(Copy.PullRequest.noPullRequest)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(20)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
    }

    /// Yes and no stand above the message box. Here they only stand where that is covered.
    @ViewBuilder
    private func foot(_ approval: ApprovalRequest, _ now: Standing) -> some View {
        let allChanges = { if window.hasSeen(approval) { Task { await app.decide(approval, .approveSession) } } }
        let isSending = socket.submittingApprovalIDs.contains(approval.id)
        if covers {
            ApprovalFoot(approval: approval, work: now.work, isSending: isSending) { action in
                if approval.isHook {
                    Task { await conversation.steps.run(action, work: now.work, approval: approval) }
                } else if let decision = action.decision {
                    Task { await app.decide(approval, decision) }
                }
            } onAllChanges: { allChanges() }
                .frame(maxWidth: 420)
                .padding(.horizontal, 20)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
        } else if approval.isFileChange {
            Button(Copy.Approval.allChanges) { allChanges() }
                .buttonStyle(.macQuiet())
                .disabled(isSending)
                .padding(.vertical, 6)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
        }
    }

    private func bar(@ViewBuilder _ content: () -> some View) -> some View {
        TopBar(isLeading: covers) {
            content()
            Spacer(minLength: 0)
            CloseButton(label: covers ? Copy.Screen.labelBackToConversation : Copy.Screen.labelClosePanel) { window.closeSide() }
        }
    }
}

/// The name of the changes with how many lines there are, in the head of a conversation that has
/// no facts of its own.
struct ChangesName: View {
    let totals: (added: Int, removed: Int)?

    var body: some View {
        HStack(spacing: 7) {
            IconView(WindowModel.Side.changes.icon)
            Text(WindowModel.Side.changes.title())
            if let totals { ChangeCounts(added: totals.added, removed: totals.removed, style: .macMono) }
        }
    }
}

// MARK: - Changes

/// What differs from the last commit, file by file.
struct ChangesPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    @ObservedObject var git: GitWork
    let session: SessionSummary
    let work: Work?
    let leftOut: Work.Changes.LeftOut?
    /// The filled button of the window stands somewhere else.
    let isQuiet: Bool
    let width: CGFloat
    /// How wide it could be, and how it asks for that.
    let widest: CGFloat
    let onWidth: (CGFloat) -> Void

    @AppStorage("SideBySide") private var isSplit = true
    @State private var open: String?
    @State private var currentStopLine: Int?
    @State private var currentStopSide: LineComment.Side?
    @State private var activeScrollTarget: ChangesTarget?
    @State private var pendingScrollTarget: ChangesTarget?
    @State private var scrollTask: Task<Void, Never>?
    @State private var showFind = false
    @State private var findQuery = ""
    @FocusState private var isFindFocused: Bool
    @FocusState private var isListFocused: Bool
    @State private var focusedCommentIDs: Set<String> = []
    @State private var showsAllFindings = false
    @State private var showsAllPlaces = false
    @State private var showsAllNotes = false
    @State private var whyLineUnsupported = false
    @State private var speechError: String?

    /// Below this there is no room for two halves.
    static let splitWidth: CGFloat = 760

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if let changes = conversation.changes {
                        content(changes, proxy: proxy)
                    } else if let problem = conversation.changesProblem {
                        VStack(alignment: .leading, spacing: 12) {
                            WorkProblem(text: problem)
                            Button(Copy.Changes.tryAgain) { Task { await conversation.loadChanges() } }
                                .buttonStyle(.macPill(isFilled: false, height: 28))
                        }
                        .padding(20)
                    } else {
                        Text(Copy.Changes.checking).type(.macRow).foregroundStyle(HG.muted).padding(20)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.bottom, 20)
            }
            .focusable()
            .focused($isListFocused)
            .onKeyPress(characters: CharacterSet(charactersIn: "]jJ")) { press in
                guard !isFindFocused, focusedCommentIDs.isEmpty,
                      press.modifiers.intersection([.command, .control, .option]).isEmpty else { return .ignored }
                return moveStop(forward: true, proxy: proxy) ? .handled : .ignored
            }
            .onKeyPress(characters: CharacterSet(charactersIn: "[kK")) { press in
                guard !isFindFocused, focusedCommentIDs.isEmpty,
                      press.modifiers.intersection([.command, .control, .option]).isEmpty else { return .ignored }
                return moveStop(forward: false, proxy: proxy) ? .handled : .ignored
            }
            .onKeyPress(characters: CharacterSet(charactersIn: "fF")) { press in
                guard !isFindFocused, focusedCommentIDs.isEmpty else { return .ignored }
                let mods = press.modifiers.intersection([.command, .control, .option, .shift])
                if mods == .command {
                    return openFindIfAvailable() ? .handled : .ignored
                }
                guard mods.isDisjoint(with: [.command, .control, .option]) else { return .ignored }
                return toggleFineOnOpenFile() ? .handled : .ignored
            }
            .onKeyPress(characters: CharacterSet(charactersIn: "yY")) { press in
                guard !isFindFocused, focusedCommentIDs.isEmpty else { return .ignored }
                let mods = press.modifiers.intersection([.command, .control, .option, .shift])
                guard mods == [.command, .option] else { return .ignored }
                return openWhyLineForFocused() ? .handled : .ignored
            }
            .onAppear {
                if !showFind { isListFocused = true }
            }
            .onDisappear {
                scrollTask?.cancel()
                scrollTask = nil
            }
            .onChange(of: window.changesTarget, initial: true) { _, target in
                guard let target else { return }
                jump(to: target, proxy: proxy)
                window.clearChangesTarget()
            }
            .onChange(of: conversation.changes, initial: true) { _, changes in
                guard let changes else { return }
                if open == nil {
                    let ordered = ReviewOrder.sort(changes.files, guardFindings: changes.guardFindings, readFirst: changes.readFirst)
                    open = pendingScrollTarget?.path ?? window.changesTarget?.path ?? window.file ?? ordered.first?.path
                }
                if let target = pendingScrollTarget {
                    pendingScrollTarget = nil
                    scheduleScroll(to: target, in: changes, proxy: proxy)
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            @Bindable var window = window
            VStack {
                if work?.singleUndo != nil {
                    SingleUndoButton(main: conversation.main, work: work, sessionID: session.id) { updated in
                        conversation.socket.take(updated)
                        Task {
                            await conversation.loadChanges()
                            await git.look()
                        }
                    }
                    .disabled(git.isBusy)
                }
                GitBox(
                    git: git, title: session.title, hasChanges: conversation.changes?.files.isEmpty == false,
                    isQuiet: isQuiet, form: $window.gitForm,
                    onDone: { Task { await conversation.loadChanges() } },
                    onOpenRequest: { window.openRequestTab() },
                    draftClient: app.client,
                    sessionID: session.id
                )
                .id(session.id)
            }
        }
        .popover(item: activeWhyLine) { target in
            if let client = app.client {
                WhyLinePopover(
                    target: target,
                    client: client,
                    onOpenMessage: { targetSessionID, messageID in
                        WhyLineNavigation.openMessage(
                            from: window,
                            targetSessionID: targetSessionID,
                            messageID: messageID,
                            existingWindow: { Desk.shared.model(.session($0)) },
                            showExisting: { Desk.shared.show($0) },
                            openMainWindow: { Desk.shared.openMain() }
                        )
                    },
                    onUnsupported: { whyLineUnsupported = true },
                    onClose: { window.clearWhyLine() }
                )
            }
        }
        .task { await conversation.loadChanges() }
        // Whatever changed the files may have committed them too.
        .task(id: conversation.changes?.tree ?? conversation.changes?.files.map(\.path).joined(separator: "\n")) {
            await git.look()
        }
    }

    @ViewBuilder
    private func content(_ changes: WorkspaceChangesResponse, proxy: ScrollViewProxy) -> some View {
        let supportsStep3 = ChangesPatch.supportsStep3(changes)
        let filteredFiles = ChangesFilter.filter(changes.files, query: showFind ? findQuery : "", in: changes)
        let review = conversation.effectiveReview
        let isReviewStale = review?.isOutOfDate(for: changes.tree) == true
        let buckets = ChangesBuckets(
            files: filteredFiles,
            guardFindings: changes.guardFindings,
            readFirst: changes.readFirst,
            reviewNotes: review?.notes ?? [],
            showsAllFindings: showsAllFindings,
            showsAllPlaces: showsAllPlaces,
            showsAllNotes: showsAllNotes
        )
        let stops = ChangesStopNavigator.stops(in: buckets.orderedFiles, readFirst: changes.readFirst)
        let recipient = ReviewRecipient.choose(session: session, agents: app.agents, models: app.models)
        let hasMultipleBuckets = buckets.groups.count > 1
            || buckets.groups.contains { $0.bucket != .other }

        head(changes, stops: stops, recipient: recipient, supportsStep3: supportsStep3, proxy: proxy)
            .padding(.horizontal, 20)
            .padding(.top, 20)
            .padding(.bottom, 16)

        if let problem = conversation.changesProblem {
            ProblemLine(text: problem) { Task { await conversation.loadChanges() } }
                .padding(.horizontal, 20)
                .padding(.bottom, 10)
        }
        if let problem = conversation.partProblem {
            ProblemLine(text: problem) { conversation.dismissPartProblem() }
                .padding(.horizontal, 20)
                .padding(.bottom, 10)
        }
        if let undo = conversation.lastPartUndo {
            undoBanner(text: Copy.Changes.partUndone(undo.path), isDisabled: conversation.isUndoingPart, onUndo: {
                Task { await conversation.undoLastPartUndo() }
            }, onDismiss: {
                conversation.dismissPartUndo()
            })
            .padding(.horizontal, 20)
            .padding(.bottom, 10)
        }
        if conversation.lastRemovedComment != nil {
            undoBanner(text: Copy.Changes.commentRemoved, isDisabled: conversation.isRestoringComment, onUndo: {
                Task { await conversation.undoDeleteLineComment() }
            }, onDismiss: {
                conversation.dismissRemovedComment()
            })
            .padding(.horizontal, 20)
            .padding(.bottom, 10)
        }

        if let review {
            reviewSection(review, isStale: isReviewStale, buckets: buckets, recipient: recipient, proxy: proxy)
        } else if let problem = conversation.reviewProblem {
            ProblemLine(text: problem) { conversation.dismissReviewProblem() }
                .padding(.horizontal, 20)
                .padding(.vertical, 10)
                .overlay(alignment: .bottom) { Rule() }
        }

        if showFind {
            findBar
                .padding(.horizontal, 20)
                .padding(.vertical, 10)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
        }

        if !changes.files.isEmpty, !changes.guardFindings.isEmpty {
            guardFindingsSummary(buckets: buckets, proxy: proxy)
                .task(id: changes.guardFindings) {
                    await app.client?.sawTests(changes.guardFindings.map(\.id), sessionID: session.id)
                }
        }
        if !changes.files.isEmpty, let readFirst = changes.readFirst, !readFirst.places.isEmpty {
            readFirstPlacesSummary(buckets: buckets, proxy: proxy)
        }

        if !filteredFiles.isEmpty {
            let partActions = supportsStep3 ? makePartActions() : nil
            ForEach(buckets.groups) { group in
                if supportsStep3 && hasMultipleBuckets {
                    MacLabel(group.title)
                        .padding(.horizontal, 20)
                        .padding(.top, 14)
                        .padding(.bottom, 6)
                }
                ForEach(group.files) { file in
                    let fileFindings = changes.guardFindings.filter { $0.path == file.path }
                    let hasClearFinding = fileFindings.contains(where: \.clear)
                    ChangedFile(
                        file: file,
                        folder: session.workspacePath,
                        isOpen: open == file.path,
                        isSplit: isSplit && width >= Self.splitWidth,
                        guardFindings: fileFindings,
                        readFirst: changes.readFirst,
                        reviewNotes: (review?.notes ?? []).filter { $0.path == file.path },
                        isReviewStale: isReviewStale,
                        comments: changes.comments.filter { $0.path == file.path },
                        findMatch: showFind ? ChangesFilter.firstMatchingLine(in: file, query: findQuery) : nil,
                        supportsStep3: supportsStep3,
                        isInReach: app.isConnected,
                        isFineInFlight: conversation.inFlightFinePaths.contains(file.path),
                        isLoadingChanges: conversation.isLoadingChanges,
                        whyLineUnsupported: whyLineUnsupported,
                        currentStopLine: open == file.path ? currentStopLine : nil,
                        currentStopSide: open == file.path ? currentStopSide : nil,
                        draftStore: Bindable(conversation).commentDrafts,
                        scrollTarget: activeScrollTarget,
                        partActions: partActions,
                        onToggle: {
                            let willOpen = open != file.path
                            open = willOpen ? file.path : nil
                            if !willOpen || activeScrollTarget?.path != file.path {
                                if activeScrollTarget?.path == file.path || willOpen {
                                    activeScrollTarget = nil
                                    currentStopLine = nil
                                    currentStopSide = nil
                                }
                            }
                            isListFocused = true
                        },
                        onWhole: { window.door.open(FileSpot(path: file.path, line: FileDiff.cached(file.diff).firstLine), FileDoor.isAlone) },
                        onFine: { fine in
                            guard !hasClearFinding else { return }
                            Task {
                                let ok = await conversation.setFileFine(file, fine: fine)
                                if ok, fine, open == file.path { open = nil }
                            }
                        },
                        onCommentFocusChange: { id, focused in
                            if focused { focusedCommentIDs.insert(id) } else { focusedCommentIDs.remove(id) }
                        },
                        onWhyLine: { path, line in
                            window.openWhyLine(
                                path: session.copyOf ?? session.workspacePath,
                                file: path,
                                line: line,
                                sessionID: session.id
                            )
                        }
                    )
                    .id("file:\(file.path)")
                }
            }
            Rule()
        } else if showFind, !ChangesFilter.normalized(findQuery).isEmpty {
            Text(Copy.Changes.noMatches)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .padding(20)
        }
    }

    private func makePartActions() -> DiffPartActions {
        DiffPartActions(
            isInReach: app.isConnected,
            inFlightPartIDs: conversation.inFlightPartIDs,
            onTakeBackPart: { target in Task { _ = await conversation.takeBackPart(target) } },
            onSetPartIncluded: { target, included in
                Task { await conversation.setPartIncluded(target, included: included) }
            },
            onCreateComment: { anchor, body in
                await conversation.createLineComment(anchor, body: body)
            },
            onUpdateComment: { comment, body in
                await conversation.updateLineComment(comment, body: body)
            },
            onDeleteComment: { comment in
                await conversation.deleteLineComment(comment)
            }
        )
    }

    @ViewBuilder
    private func head(
        _ changes: WorkspaceChangesResponse,
        stops: [ChangesTarget],
        recipient: ReviewRecipient?,
        supportsStep3: Bool,
        proxy: ScrollViewProxy
    ) -> some View {
        let count = changes.files.count
        let review = conversation.effectiveReview
        let isReviewing = review?.state == .running
        VStack(alignment: .leading, spacing: 8) {
            Text(title(changes))
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Group {
                Text(note(changes))
                if let leftOut, leftOut.files > 0 { Text(Copy.Changes.leftOut(leftOut.files, leftOut.places ?? [])) }
            }
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)

            if changes.isGitRepo, count > 0, let readFirst = changes.readFirst, !readFirst.isEmpty {
                let firstLines = ChangesBuckets.readFirstLineCount(in: readFirst)
                let labels = readFirst.touchLabels.joined(separator: ", ")
                let summary = [
                    firstLines > 0 && readFirst.total > 0 ? Copy.Review.readFirst(first: firstLines, total: readFirst.total) : nil,
                    labels.isEmpty ? nil : labels,
                ].compactMap { $0 }.joined(separator: ". ")
                if !summary.isEmpty {
                    Button {
                        if let first = stops.first { jump(to: first, proxy: proxy) }
                    } label: {
                        Text(summary)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.row)
                    .disabled(stops.isEmpty)
                }
            }

            let showsSpaceToggle = ChangesPatch.showsSpaceToggle(in: changes, ignoreSpace: conversation.ignoreSpace)
            if changes.isGitRepo || showsSpaceToggle || count > 0 {
                let canReview = changes.isGitRepo && count > 0 && supportsStep3
                    && !conversation.isReviewUnsupported && !isReviewing
                // Two are used all the time. The others are one click further.
                HStack(spacing: 16) {
                    // One button checks both: what was asked for, and the code. An older helper only reviews.
                    if canReview, socket.asked?.with != nil {
                        Button(Copy.Finished.check) { Task { await socket.checkAsked() } }
                            .plainButton(HG.muted)
                            .help(socket.asked?.with.map { Copy.Finished.reads($0.name) } ?? "")
                            .disabled(!app.isConnected || socket.asked?.asked?.state == "running")
                    } else if canReview, let recipient {
                        Button(recipient.label) { Task { await conversation.startReview(agentID: recipient.agentID) } }
                            .plainButton(HG.muted)
                            .disabled(!app.isConnected || conversation.isReviewActionInFlight)
                    }
                    HStack(spacing: 2) {
                        if changes.isGitRepo, count > 0 {
                            IconButton(.search, Copy.Changes.find, keys: "⌘F") { openFind() }
                        }
                        // While it reads, the way to stop is in sight.
                        if readsSummary {
                            IconButton(.speak, Copy.Speaking.stopReading, isActive: true) { readSummary(changes) }
                        }
                        MoreMenu(label: Copy.Places.moreActions) {
                            if count > 0 {
                                Button(readsSummary ? Copy.Speaking.stopReading : Copy.Speaking.readSummary, sign: readsSummary ? .stop : .speak) { readSummary(changes) }
                            }
                            if changes.isGitRepo {
                                if count > 0 {
                                    Button(Copy.Multi.askAboutChanges, sign: .ask) { ask() }
                                    Button(Copy.Screen.labelCopyChanges, sign: .copy) { Clipboard.copy(changes.files.map(\.diff).joined(separator: "\n")) }
                                }
                            }
                            if showsSpaceToggle {
                                Button(conversation.ignoreSpace ? Copy.Changes.showSpaces : Copy.Changes.hideSpaces, sign: conversation.ignoreSpace ? .eye : .eyeOff) {
                                    Task { await conversation.toggleIgnoreSpace() }
                                }
                                .disabled(!app.isConnected || conversation.isLoadingChanges)
                            }
                            if changes.isGitRepo, count > 0, widest >= Self.splitWidth {
                                let shows = isSplit && width >= Self.splitWidth
                                Button(shows ? Copy.Screen.labelSingleColumn : Copy.Screen.labelSideBySide, sign: .panel) {
                                    isSplit = !shows
                                    if !shows, width < Self.splitWidth { onWidth(Self.splitWidth) }
                                }
                            }
                            if changes.isGitRepo {
                                Divider()
                                Button(Copy.Screen.labelRestore, sign: .undo) { window.ask = .restore(session.id, before: nil) }
                                    .help(Copy.Screen.labelRestoreFilesToHowTheyWereBefore)
                            }
                        }
                    }
                    .atEdge(canReview && recipient != nil ? [] : .leading)
                }
                .padding(.top, 2)

                if canReview, recipient == nil {
                    Text(Copy.Review.noAgent)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let speechError {
                ProblemLine(text: speechError) { self.speechError = nil }
                    .padding(.top, 4)
            }
        }
    }

    private var readsSummary: Bool {
        let target = MacSpeechPlayback.Target.changes(sessionID: session.id)
        return MacSpeechPlayback.shared.isReading(target)
            || (MacSpeechPlayback.shared.activeTarget == target && MacSpeechPlayback.shared.isPreparing)
    }

    private func readSummary(_ changes: WorkspaceChangesResponse) {
        speechError = nil
        let started = MacSpeechPlayback.shared.toggleChanges(
            files: VoiceControlsModel.fileChanges(from: changes),
            sessionID: session.id
        )
        if !started, let error = MacSpeechPlayback.shared.error {
            speechError = error.message
        }
    }

    @ViewBuilder
    private func reviewSection(
        _ review: ChangeReview,
        isStale: Bool,
        buckets: ChangesBuckets,
        recipient: ReviewRecipient?,
        proxy: ScrollViewProxy
    ) -> some View {
        let shouldShow = conversation.reviewProblem != nil
            || review.state == .running
            || review.state == .failed
            || !review.summary.isEmpty
            || !review.notes.isEmpty
        if shouldShow {
            VStack(alignment: .leading, spacing: Sized.blockGap) {
                if let problem = conversation.reviewProblem {
                    ProblemLine(text: problem) { conversation.dismissReviewProblem() }
                }
                if review.state == .running {
                    HStack(spacing: 10) {
                        StatusMark(kind: .working, size: 12)
                        Text(Copy.Review.reviewing)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        IconButton(.stop, Copy.Review.stop, size: Sized.iconSmall) { Task { await conversation.cancelReview() } }
                            .disabled(!app.isConnected || conversation.isReviewActionInFlight)
                    }
                } else {
                    if socket.asked != nil, !review.summary.isEmpty {
                        MacLabel(Copy.Finished.code)
                    }
                    if !review.summary.isEmpty {
                        Text(verbatim: review.summary)
                            .type(Sized.note)
                            .foregroundStyle(review.state == .failed ? HG.bad : HG.muted)
                            .opacity(isStale ? 0.6 : 1)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if isStale {
                        let layout = typeSize.isAccessibilitySize
                            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
                        layout {
                            Text(Copy.Review.stale)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .opacity(0.75)
                            if let recipient {
                                Button(Copy.Review.reviewAgain) {
                                    Task { await conversation.startReview(agentID: recipient.agentID) }
                                }
                                .plainButton(HG.muted)
                                .help(recipient.label)
                                .disabled(!app.isConnected || conversation.isReviewActionInFlight)
                            }
                        }
                    }
                    if !buckets.visibleNotes.isEmpty {
                        VStack(alignment: .leading, spacing: Sized.itemGap) {
                            ForEach(buckets.visibleNotes) { note in
                                Button {
                                    jump(to: ChangesTarget(path: note.path, line: note.line), proxy: proxy)
                                } label: {
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(verbatim: note.line.map { "\(note.path):\($0)" } ?? note.path)
                                            .type(.macMonoSmall)
                                            .foregroundStyle(HG.dim)
                                            .lineLimit(1)
                                            .truncationMode(.head)
                                        Text(verbatim: note.text)
                                            .type(Sized.note)
                                            .foregroundStyle(HG.muted)
                                            .multilineTextAlignment(.leading)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .buttonStyle(.row)
                                .opacity(isStale ? 0.6 : 1)
                            }
                            if buckets.hiddenNotesCount > 0 {
                                Button(Copy.Checks.showMoreFindings(buckets.hiddenNotesCount)) { showsAllNotes = true }
                                    .plainButton(HG.muted)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func guardFindingsSummary(buckets: ChangesBuckets, proxy: ScrollViewProxy) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(Copy.Changes.guardFindings)
                .type(Sized.note)
                .foregroundStyle(HG.dim)
                .accessibilityAddTraits(.isHeader)
            ForEach(buckets.visibleFindings) { finding in
                Button {
                    jump(to: ChangesTarget(path: finding.path, line: finding.line, side: ChangesScrollAnchor.jumpSide(for: finding)), proxy: proxy)
                } label: {
                    TestComparison(finding: finding)
                        .accessibilityHint(finding.fact)
                }
                .buttonStyle(.row)
            }
            if buckets.hiddenFindingsCount > 0 {
                Button(Copy.Checks.showMoreFindings(buckets.hiddenFindingsCount)) { showsAllFindings = true }
                    .plainButton(HG.muted)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private func readFirstPlacesSummary(buckets: ChangesBuckets, proxy: ScrollViewProxy) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(Copy.Changes.placesToRead)
                .type(Sized.note)
                .foregroundStyle(HG.dim)
                .accessibilityAddTraits(.isHeader)
            ForEach(buckets.visiblePlaces) { place in
                Button {
                    jump(to: ChangesTarget(path: place.path, line: place.first, side: place.side == "base" ? .old : .new), proxy: proxy)
                } label: {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(verbatim: place.first == place.last ? "\(place.path):\(place.first)" : "\(place.path):\(place.first)-\(place.last)")
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.head)
                        if !place.reason.isEmpty {
                            Text(verbatim: place.reason)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .multilineTextAlignment(.leading)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.row)
            }
            if buckets.hiddenPlacesCount > 0 {
                Button(Copy.Checks.showMoreFindings(buckets.hiddenPlacesCount)) { showsAllPlaces = true }
                    .plainButton(HG.muted)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private var findBar: some View {
        HStack(spacing: 8) {
            TextField("", text: $findQuery, prompt: Text(Copy.Changes.findPlaceholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macRow)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                .focused($isFindFocused)
                .accessibilityLabel(Copy.Changes.findPlaceholder)
                .onExitCommand { closeFind() }
            CloseButton(label: Copy.Changes.close) { closeFind() }
        }
    }

    private func undoBanner(
        text: String,
        isDisabled: Bool = false,
        onUndo: @escaping () -> Void,
        onDismiss: @escaping () -> Void
    ) -> some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
        return layout {
            Text(text)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(Copy.Changes.undoPart, .undo, action: onUndo)
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!app.isConnected || isDisabled)
            CloseButton(label: Copy.Changes.dismiss, action: onDismiss)
        }
    }

    private func openFindIfAvailable() -> Bool {
        guard let changes = conversation.changes, changes.isGitRepo, !changes.files.isEmpty else {
            return false
        }
        openFind()
        return true
    }

    private func openFind() {
        showFind = true
        isFindFocused = true
    }

    private func closeFind() {
        findQuery = ""
        showFind = false
        isFindFocused = false
        isListFocused = true
    }

    private func moveStop(forward: Bool, proxy: ScrollViewProxy) -> Bool {
        guard let changes = conversation.changes else { return false }
        let filtered = ChangesFilter.filter(changes.files, query: showFind ? findQuery : "", in: changes)
        let ordered = ReviewOrder.sort(filtered, guardFindings: changes.guardFindings, readFirst: changes.readFirst)
        let stops = ChangesStopNavigator.stops(in: ordered, readFirst: changes.readFirst)
        let target = forward
            ? ChangesStopNavigator.next(after: open, line: currentStopLine, in: stops)
            : ChangesStopNavigator.previous(before: open, line: currentStopLine, in: stops)
        guard let target else { return false }
        jump(to: target, proxy: proxy)
        return true
    }

    private func toggleFineOnOpenFile() -> Bool {
        guard app.isConnected, !conversation.isLoadingChanges,
              let open, let changes = conversation.changes,
              ChangesPatch.supportsStep3(changes),
              let file = changes.files.first(where: { $0.path == open }),
              let isFine = file.isFine,
              let hash = file.contentHash, !hash.isEmpty,
              !conversation.inFlightFinePaths.contains(file.path),
              !changes.guardFindings.contains(where: { $0.path == file.path && $0.clear }) else {
            return false
        }
        let nextFine = !isFine
        Task {
            let ok = await conversation.setFileFine(file, fine: nextFine)
            if ok, nextFine, self.open == file.path { self.open = nil }
        }
        return true
    }

    private var activeWhyLine: Binding<WhyLineTarget?> {
        Binding(
            get: { app.client == nil || whyLineUnsupported ? nil : window.whyLine },
            set: { next in if next == nil { window.clearWhyLine() } }
        )
    }

    private func openWhyLineForFocused() -> Bool {
        guard app.isConnected, app.client != nil, !whyLineUnsupported,
              let path = open,
              let file = conversation.changes?.files.first(where: { $0.path == path }),
              !file.status.contains("D") else {
            return false
        }
        let diff = FileDiff.cached(file.diff)
        let focusedLine = currentStopSide == .old ? nil : currentStopLine
        guard let line = focusedLine ?? WhyLineHitTest.firstCurrentLine(in: diff) else {
            return false
        }
        window.openWhyLine(
            path: session.copyOf ?? session.workspacePath,
            file: path,
            line: line,
            sessionID: session.id
        )
        return true
    }

    private func jump(to target: ChangesTarget, proxy: ScrollViewProxy) {
        if showFind, let changes = conversation.changes {
            let visible = ChangesFilter.filter(changes.files, query: findQuery, in: changes)
            if !visible.contains(where: { $0.path == target.path }) {
                closeFind()
            }
        }
        open = target.path
        currentStopLine = target.line
        currentStopSide = target.side
        activeScrollTarget = target
        if let changes = conversation.changes {
            scheduleScroll(to: target, in: changes, proxy: proxy)
        } else {
            pendingScrollTarget = target
        }
    }

    private func scheduleScroll(to target: ChangesTarget, in changes: WorkspaceChangesResponse, proxy: ScrollViewProxy) {
        scrollTask?.cancel()
        let splitNow = isSplit && width >= Self.splitWidth
        let supportsStep3 = ChangesPatch.supportsStep3(changes)
        let anchorID: String
        let anchor: UnitPoint
        if supportsStep3,
           let file = changes.files.first(where: { $0.path == target.path }),
           ChangesScrollAnchor.matches(file: file, target: target, isSplit: splitNow) {
            anchorID = ChangesScrollAnchor.lineID(target)
            anchor = .center
        } else {
            anchorID = ChangesScrollAnchor.fileID(target.path)
            anchor = .top
        }
        scrollTask = Task { @MainActor in
            // Bring the file into the lazy stack before looking up a line inside it.
            await Task.yield()
            guard !Task.isCancelled else { return }
            let fileID = ChangesScrollAnchor.fileID(target.path)
            if anchorID != fileID {
                proxy.scrollTo(fileID, anchor: .top)
                await Task.yield()
            }
            guard !Task.isCancelled else { return }
            withAnimation(nil) {
                proxy.scrollTo(anchorID, anchor: anchor)
            }
        }
    }

    private func title(_ changes: WorkspaceChangesResponse) -> String {
        guard changes.isGitRepo else { return Copy.Screen.labelNoGitHere }
        guard changes.files.isEmpty else { return Copy.Screen.labelChanged("\(CountWords.files(changes.files.count))") }
        if conversation.ignoreSpace { return Copy.Changes.onlyWhitespace }
        return ahead == nil ? Copy.Screen.labelNoChanges : Copy.Screen.labelAllChangesCommitted
    }

    /// Commits that are here and nowhere further.
    private var ahead: (count: Int, of: String)? {
        guard let state = git.state else { return nil }
        if let into = state.bringsBackInto, let count = state.aheadOfOriginal { return (count, into) }
        guard !state.isOnMain, state.aheadOfMain > 0, let main = state.mainBranch else { return nil }
        return (state.aheadOfMain, main)
    }

    private func note(_ changes: WorkspaceChangesResponse) -> String {
        guard changes.isGitRepo else {
            return Copy.Screen.labelThisFolderIsnTTrackedByGit
        }
        let branch = changes.branch.map { Copy.Screen.labelOn("\($0)") } ?? ""
        if changes.files.isEmpty {
            if conversation.ignoreSpace { return Copy.Changes.onlyWhitespaceNote }
            if let ahead {
                return Copy.Screen.labelNotInYet(ahead.count, "\(CountWords.commits(ahead.count))", "\(branch)", "\(ahead.of)")
            }
        }
        guard let totals = conversation.changeTotals else { return Copy.Screen.labelAllChangesAreCommitted2("\(branch)") }
        return Copy.Screen.labelUncommittedChanges2("\(branch)", "\(CountWords.changes(added: totals.added, removed: totals.removed))")
    }

    private func ask() {
        if conversation.draft.isEmpty { conversation.draft = Copy.Screen.labelReviewTheChangesInThisFolderAnd }
        if width >= 0, window.hasSide { window.focus() }
    }
}

struct ChangedFile: View {
    @Environment(\.dynamicTypeSize) private var typeSize

    let file: ChangedFileItem
    let folder: String
    let isOpen: Bool
    let isSplit: Bool
    let guardFindings: [GuardFinding]
    let readFirst: ReadFirst?
    let reviewNotes: [ChangeReview.Note]
    let isReviewStale: Bool
    let comments: [LineComment]
    let findMatch: String?
    let supportsStep3: Bool
    let isInReach: Bool
    let isFineInFlight: Bool
    let isLoadingChanges: Bool
    let whyLineUnsupported: Bool
    let currentStopLine: Int?
    let currentStopSide: LineComment.Side?
    @Binding var draftStore: DiffCommentDraftStore
    let scrollTarget: ChangesTarget?
    let partActions: DiffPartActions?
    let onToggle: () -> Void
    let onWhole: () -> Void
    let onFine: (Bool) -> Void
    let onCommentFocusChange: (String, Bool) -> Void
    let onWhyLine: (String, Int) -> Void

    @ScaledMetric(relativeTo: .footnote) private var diffPitch: CGFloat = 21
    @State private var diffWidth: CGFloat = 0

    private var clearFindingCount: Int { guardFindings.filter(\.clear).count }
    private var canMarkFine: Bool {
        supportsStep3 && file.isFine != nil && file.contentHash != nil && clearFindingCount == 0
    }

    var body: some View {
        let diff = FileDiff.cached(file.diff)
        let partBindings = supportsStep3 ? DiffPartBinder.bind(places: diff.places, in: file) : [:]
        let isFine = file.isFine == true
        let rowLayout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))

        VStack(alignment: .leading, spacing: 0) {
            rowLayout {
                Button(action: onToggle) {
                    HStack(spacing: 12) {
                        Chevron(direction: isOpen ? .down : .forward, width: isOpen ? 9 : 4.5, lineWidth: 1.4)
                            .foregroundStyle(HG.dim)
                            .frame(width: 9)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: file.path)
                                .type(.monoSmall)
                                .foregroundStyle(isFine ? HG.muted : HG.ink)
                                .lineLimit(1)
                                .truncationMode(isOpen ? .head : .middle)
                            Text(note(diff))
                                .type(.macNote)
                                .foregroundStyle(clearFindingCount > 0 ? HG.bad : HG.muted)
                            if let findMatch {
                                Text(verbatim: findMatch)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.dim)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                            }
                        }
                        Spacer(minLength: 0)
                        ChangeCounts(added: diff.added, removed: diff.removed)
                    }
                    .frame(minHeight: 54)
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityHint(isOpen ? Copy.Screen.labelHidesChanges : Copy.Screen.labelShowsChanges)
                .contextMenu { actions(diff) }

                if canMarkFine, !isOpen {
                    Button(isFine ? Copy.Changes.unmark : Copy.Changes.fine) { onFine(!isFine) }
                        .plainButton(HG.muted)
                        .disabled(!isInReach || isLoadingChanges || isFineInFlight)
                }
            }
            .padding(.horizontal, 20)
            .overlay(alignment: .top) { Rule() }

            if isOpen {
                if !reviewNotes.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(reviewNotes) { note in
                            Text(verbatim: note.line.map { Copy.Screen.labelLine("\($0)", "\(note.text)") } ?? note.text)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .opacity(isReviewStale ? 0.6 : 1)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                }

                if !file.docLines.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(file.docLines.enumerated()), id: \.offset) { _, line in
                            Text(verbatim: line)
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                }

                if diff.isEmpty, file.docLines.isEmpty {
                    Text(Copy.Screen.labelNoLineChangesToShowForThis)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 12)
                } else if !diff.isEmpty {
                    Group {
                        if supportsStep3 {
                            if isSplit, !diff.isNewFile {
                                SplitDiffLines(
                                    places: diff.places,
                                    language: .of(path: file.path),
                                    path: file.path,
                                    partBindings: partBindings,
                                    comments: comments,
                                    partActions: partActions,
                                    sidePadding: 20,
                                    externalDraftStore: $draftStore,
                                    scrollTarget: scrollTarget,
                                    onCommentFocusChange: onCommentFocusChange
                                )
                            } else {
                                UnifiedDiffLines(
                                    places: diff.places,
                                    language: .of(path: file.path),
                                    path: file.path,
                                    partBindings: partBindings,
                                    comments: comments,
                                    partActions: partActions,
                                    sidePadding: 20,
                                    externalDraftStore: $draftStore,
                                    scrollTarget: scrollTarget,
                                    onCommentFocusChange: onCommentFocusChange
                                )
                            }
                        } else if isSplit, !diff.isNewFile {
                            SplitDiffLines(
                                places: diff.places,
                                language: .of(path: file.path),
                                sidePadding: 20
                            )
                        } else {
                            DiffLines(
                                places: diff.places,
                                language: .of(path: file.path),
                                sidePadding: 20
                            )
                        }
                    }
                    .lineHistory(enabled: supportsStep3 && !whyLineUnsupported && isInReach && !isDeleted) { number in
                        onWhyLine(file.path, number)
                    }
                    .padding(.vertical, 8)
                    .background(HG.code)
                    .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { diffWidth = $0 }
                    // Compact diffs have no comment tap handler, so Option-click cannot double-fire or shift on 1 pt hunk rules.
                    .simultaneousGesture(
                        SpatialTapGesture(coordinateSpace: .local).onEnded { value in
                            guard !supportsStep3,
                                  NSEvent.modifierFlags.contains(.option),
                                  !whyLineUnsupported,
                                  isInReach,
                                  !isDeleted else {
                                return
                            }
                            let hitLine: Int?
                            if isSplit, !diff.isNewFile {
                                hitLine = WhyLineHitTest.splitLine(
                                    y: value.location.y,
                                    pitch: diffPitch,
                                    topPadding: 8,
                                    places: diff.places,
                                    isLeftHalf: value.location.x < diffWidth / 2,
                                    usesCompactGaps: true,
                                    hasOverlays: false
                                )
                            } else {
                                hitLine = WhyLineHitTest.unifiedLine(
                                    y: value.location.y,
                                    pitch: diffPitch,
                                    topPadding: 8,
                                    places: diff.places,
                                    usesCompactGaps: true,
                                    hasOverlays: false
                                )
                            }
                            if let hitLine {
                                onWhyLine(file.path, hitLine)
                            }
                        },
                        including: supportsStep3 ? .none : .all
                    )
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
                }
                HStack(spacing: 16) {
                    mainActions(diff)
                    MoreMenu { moreActions(diff) }
                }
                .buttonStyle(.macQuiet())
                .padding(.horizontal, 20)
                .padding(.vertical, 6)
                .contextMenu { actions(diff) }
            }
        }
    }

    /// Everything that can be done with the file, for the right click.
    @ViewBuilder
    private func actions(_ diff: FileDiff) -> some View {
        mainActions(diff)
        moreActions(diff)
    }

    @ViewBuilder
    private func mainActions(_ diff: FileDiff) -> some View {
        let fullPath = (folder as NSString).appendingPathComponent(file.path)
        if canMarkFine {
            let isFine = file.isFine == true
            Button(isFine ? Copy.Changes.unmark : Copy.Changes.fine) { onFine(!isFine) }
                .disabled(!isInReach || isLoadingChanges || isFineInFlight)
        }
        if !isDeleted {
            Button(Copy.Screen.labelOpen, action: onWhole)
        }
        Button(Copy.Files.copyPath, sign: .copy) { Clipboard.copy(fullPath) }
        if !diff.isEmpty {
            Button(Copy.Screen.labelCopyChanges, sign: .copy) { Clipboard.copy(file.diff) }
        }
    }

    @ViewBuilder
    private func moreActions(_ diff: FileDiff) -> some View {
        let path = (folder as NSString).appendingPathComponent(file.path)
        if !isDeleted {
            if !whyLineUnsupported, isInReach, let line = preferredWhyLine(diff) {
                Button(Copy.WhyLine.menuItem) { onWhyLine(file.path, line) }
            }
            Button(Copy.Files.openOutside) { Outside.openInEditor(path) }
            Button(Copy.Screen.labelShowInFinder) { Outside.showInFinder(path) }
        }
    }

    private func preferredWhyLine(_ diff: FileDiff) -> Int? {
        let focusedLine = currentStopSide == .old ? nil : currentStopLine
        return focusedLine ?? WhyLineHitTest.firstCurrentLine(in: diff)
    }

    private var isDeleted: Bool { file.status.contains("D") }

    private func note(_ diff: FileDiff) -> String {
        ChangesFileNote.text(file: file, diff: diff, clearFindingCount: clearFindingCount, readFirst: readFirst)
    }
}

// MARK: - Plan

private struct PlanPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    let session: SessionSummary
    let steps: [PlanStep]
    let isWorking: Bool
    let groupRef: Work.Group?
    let isGitRepo: Bool
    let isQuiet: Bool

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if let progress = PlanProgress(steps: steps, isWorking: isWorking) {
                    Text(progress.title)
                        .type(.macTitle)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                    if let count = progress.count {
                        Text(Copy.Screen.labelStep2("\(count)")).type(.macRow).foregroundStyle(HG.muted).padding(.top, 6)
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
                            PlanRow(step: step, isWorking: isWorking)
                                .contextMenu {
                                    if app.night != nil, !isWorking, isGitRepo, step.status == .pending {
                                        Button(Copy.Night.queueForTonight, sign: .moon) {
                                            window.queuePoint(step.title, session: session, index: index, app: app)
                                        }
                                    }
                                }
                        }
                    }
                    .padding(.top, 16)
                } else if groupRef == nil {
                    Text(Copy.Screen.labelNoPlanYet).type(.macTitle).foregroundStyle(HG.ink)
                    Text(Copy.Screen.labelTheAgentWritesAPlanForLonger)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .padding(.top, 6)
                }
                PlanGroupSection(
                    session: session,
                    steps: steps,
                    groupRef: groupRef,
                    isGitRepo: isGitRepo,
                    isQuiet: isQuiet
                )
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct PreviewProofPage: View {
    let client: APIClient
    let sessionID: String
    let status: ProofStatus
    let media: ProofMediaLoader?
    @State private var proof: ProofSummary?
    @State private var problem: String?
    @State private var unsupported = false

    var body: some View {
        ProofView(proof: proof, status: status, isStandalone: true,
                  isUnsupported: unsupported, problem: problem, loadMedia: media)
            .task(id: status) {
                do {
                    let result = try await client.fetchProofStatus(sessionID: sessionID)
                    guard !Task.isCancelled else { return }
                    proof = result.value
                    unsupported = !result.isSupported
                    problem = nil
                } catch { if !error.isCancellation { problem = error.localizedDescription } }
            }
    }
}

/// Build 12 numbers a message once per team. Both participants get a copy, sometimes in separate updates.
struct TeamMessage: Identifiable, Equatable {
    let id: Int
    let sender: Int
    let recipient: Int
    let text: String
    let challenge: Bool

    init?(_ record: [String: Any]) {
        guard let sequence = record["seq"] as? Int, sequence > 0,
              let from = record["from"] as? Int, (1...3).contains(from),
              let to = record["to"] as? Int, (1...3).contains(to), from != to,
              let body = record["text"] as? String, !body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        id = sequence
        sender = from
        recipient = to
        text = body
        challenge = (record["kind"] as? String) == "challenge"
    }
}

/// Reads the durable helper step, so the team stays inspectable after a restart.
struct TeamEvidence: Equatable {
    let id: String
    let owner: Int
    let size: Int
    let role: String
    let effort: String
    let phase: String
    let assignment: String
    let after: [Int]
    let notes: [String]
    let messages: [TeamMessage]
    let files: [String]
    let conflicts: [String]
    let problem: String
    let decision: String
    let combined: String
    let result: String
    private let excerpt: String
    let review: String
    let reply: String
    let separate: Bool
    let readOnly: Bool
    let access: String
    let selection: String
    let reported: String
    let usage: String
    let session: String

    init?(_ args: [String: Any]) {
        func text(_ field: String) -> String {
            (args[field] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        }
        guard !text("team_id").isEmpty,
              let number = args["owner"] as? Int, (1...3).contains(number) else { return nil }
        id = text("team_id")
        owner = number
        size = min(3, max(number, args["team_size"] as? Int ?? number))
        role = text("role")
        effort = text("effort").isEmpty ? "" : EffortLine.word(ReasoningEffort(text("effort")))
        phase = text("phase")
        assignment = text("assignment").isEmpty ? text("task") : text("assignment")
        after = (args["after"] as? [Int] ?? []).filter { $0 > 0 && $0 < number }
        notes = args["exchange"] as? [String] ?? []
        messages = (args["messages"] as? [[String: Any]] ?? []).compactMap(TeamMessage.init)
        files = args["files"] as? [String] ?? []
        conflicts = args["overlap"] as? [String] ?? []
        problem = text("problem")
        decision = text("decision")
        combined = text("combined")
        result = text("contribution")
        excerpt = Self.excerpt(result, agent: text("agent"))
        review = text("review")
        reply = text("reply")
        readOnly = args["read_only"] as? Bool ?? true
        separate = args["separate_copy"] as? Bool ?? !readOnly
        session = text("session")
        access = [text("agent"), readOnly ? Copy.Helpers.reader : Copy.Helpers.writer].filter { !$0.isEmpty }.joined(separator: ", ")
        selection = [text("requested"), text("model_name")].filter { !$0.isEmpty }.joined(separator: " → ")
        reported = (args["reported"] as? [String] ?? []).joined(separator: ", ")
        if let incoming = args["tokens_in"] as? Int, let outgoing = args["tokens_out"] as? Int {
            usage = Copy.AgentBoard.usage(incoming, outgoing)
        } else { usage = "" }
    }

    /// Helping._answer prepends a status and sometimes a list of files. Those already have
    /// dedicated fields on the board. Keep the full, unmodified result in the agent detail.
    private static func excerpt(_ report: String, agent: String) -> String {
        var sections = report.components(separatedBy: "\n\n")
        guard sections.count > 1, sections.first == "\(agent) has finished." else { return report }
        sections.removeFirst()
        if sections.count > 1, sections[0].hasPrefix("Changed files:\n") || sections[0] == "It changed no files." {
            sections.removeFirst()
        }
        return sections.joined(separator: "\n\n")
    }

    /// Failed work and unresolved clashes take priority over a positive report.
    var summary: String {
        if !problem.isEmpty { return problem }
        if !conflicts.isEmpty { return Copy.Helpers.overlap + "\n" + conflicts.joined(separator: ", ") }
        return excerpt.isEmpty ? assignment : excerpt
    }
}

struct TeamBoard: Identifiable {
    struct Member: Identifiable {
        let entry: AgentsPanelView.Entry
        let evidence: TeamEvidence
        var id: String { entry.id }
    }

    struct Note: Identifiable, Equatable {
        let id: Int
        let sender: String
        let recipient: String
        let text: String
        let challenge: Bool
    }

    let id: String
    let members: [Member]
    let size: Int
    let notes: [Note]
    var separate: Bool { members.contains { $0.evidence.separate } }
    var decision: String? { members.map(\.evidence.decision).first { !$0.isEmpty } }
    var combined: String? { members.map(\.evidence.combined).first { !$0.isEmpty } }
    var needsReview: Bool {
        members.contains { $0.entry.displayStatus == .failed || !$0.evidence.conflicts.isEmpty }
            || notes.contains(where: \.challenge)
    }

    var sharedAccess: Bool? {
        guard separate, let first = members.first?.evidence.readOnly,
              members.allSatisfy({ $0.evidence.readOnly == first }) else { return nil }
        return first
    }

    var progress: String {
        let checked = members.filter { $0.evidence.phase == "Reviewed" && $0.entry.displayStatus == .arrived }.count
        if checked > 0 || members.contains(where: { ["Cross-checking", "Answering"].contains($0.evidence.phase) }) {
            return Copy.Helpers.checked(checked, size)
        }
        let active = members.reduce(0) { $0 + $1.entry.activeCount }
        return active > 0 ? Copy.Helpers.workingOf(active, size) : Copy.Helpers.count(size)
    }

    /// The parent transcript may interleave teams with ordinary agents. The latest team appears first.
    static func groups(_ entries: [AgentsPanelView.Entry]) -> [TeamBoard] {
        var order = [String]()
        var grouped = [String: [Member]]()
        for entry in entries {
            guard let team = entry.team else { continue }
            if grouped[team.id] == nil { order.append(team.id) }
            grouped[team.id, default: []].append(Member(entry: entry, evidence: team))
        }
        return order.reversed().map { id in
            let members = (grouped[id] ?? []).sorted { $0.evidence.owner < $1.evidence.owner }
            let size = members.map(\.evidence.size).max() ?? members.count
            return TeamBoard(id: id, members: members, size: size, notes: notes(for: members))
        }
    }

    static func notes(for members: [Member]) -> [Note] {
        func role(_ number: Int) -> String {
            let found = members.first { $0.evidence.owner == number }?.evidence.role ?? ""
            return found.isEmpty ? Copy.AgentBoard.agent(number) : found
        }
        var seen = Set<Int>()
        let messages = members.flatMap(\.evidence.messages).filter { seen.insert($0.id).inserted }
        if !messages.isEmpty {
            return messages.sorted { $0.id < $1.id }.map {
                Note(id: $0.id, sender: role($0.sender), recipient: role($0.recipient), text: $0.text, challenge: $0.challenge)
            }
        }

        // Older sessions have overlapping per-agent histories only. A note is next when
        // every participant who saw it has reached it. Advance just one copy per history
        // to preserve identical sends. For inconsistent histories, prefer the first owner.
        var merged = [String]()
        var histories = members.map { $0.evidence.notes[...] }
        while let first = histories.compactMap(\.first).first {
            let next = histories.compactMap(\.first).first { line in
                histories.allSatisfy { $0.first == line || !$0.contains(line) }
            } ?? first
            merged.append(next)
            for index in histories.indices where histories[index].first == next {
                histories[index].removeFirst()
            }
        }
        return merged.enumerated().map { index, line in
            if let split = line.range(of: "   ") {
                let names = line[..<split.lowerBound].components(separatedBy: " → ")
                if names.count == 2 {
                    let text = String(line[split.upperBound...])
                    let challenge = text.range(of: #"^[\s*#_]*CHALLENGE\b"#, options: [.regularExpression, .caseInsensitive]) != nil
                    return Note(id: index, sender: names[0], recipient: names[1], text: text, challenge: challenge)
                }
            }
            return Note(id: index, sender: "", recipient: "", text: line, challenge: false)
        }
    }
}

/// One team per request. Roles open their original sessions. Messages are shared by the whole board.
private struct TeamBoardView: View {
    let board: TeamBoard
    @Binding var selectedID: String?
    let onOpen: (String) -> Void

    @State private var showEarlier = false
    @State private var hovered: String?

    var body: some View {
        let sharedModel = board.members.first?.entry
        let sameModel = board.members.allSatisfy {
            $0.entry.modelLabel == sharedModel?.modelLabel && $0.entry.providerID == sharedModel?.providerID
        }
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 7) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) {
                        heading
                        Spacer(minLength: 0)
                        progress
                    }.fixedSize(horizontal: false, vertical: true)
                    VStack(alignment: .leading, spacing: 4) { heading; progress }
                }
                if sameModel || board.sharedAccess != nil {
                    HStack(spacing: 10) {
                        if sameModel, let sharedModel {
                            modelLabel(sharedModel)
                            Spacer(minLength: 0)
                        }
                        if let reading = board.sharedAccess {
                            HStack(spacing: 5) {
                                IconView(reading ? .eye : .edit, size: 14, color: HG.muted)
                                Text(reading ? Copy.Helpers.reader : Copy.AgentBoard.editing)
                                    .type(.label).foregroundStyle(HG.muted)
                            }
                        }
                    }
                }
                if let decision = board.decision {
                    Text(verbatim: decision).type(.small).foregroundStyle(board.needsReview ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
                if let combined = board.combined {
                    Button { onOpen(combined) } label: {
                        IconLabel(icon: .changes, title: Copy.Helpers.reviewCopy)
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .smallStrong))
                    .accessibilityIdentifier("agents.reviewCopy")
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(HG.raised)
            ForEach(board.members) { member in
                Rule()
                row(member, showModel: !sameModel)
            }
            if !board.notes.isEmpty {
                Rule()
                messages
            }
        }
    }

    private var heading: some View {
        HStack(spacing: 7) {
            IconView(board.separate ? .branch : .eye, size: 16, color: HG.muted)
            Text(board.separate ? Copy.AgentBoard.copies : Copy.AgentBoard.review)
                .type(.rowStrong).foregroundStyle(HG.ink)
        }
        .accessibilityAddTraits(.isHeader)
    }

    private var progress: some View {
        Text(verbatim: board.progress).type(.label).foregroundStyle(HG.muted).monospacedDigit()
    }

    private func modelLabel(_ entry: AgentsPanelView.Entry) -> some View {
        HStack(spacing: 6) {
            ProviderMark(providerID: entry.providerID, size: 14)
            Text(verbatim: entry.modelLabel).type(.label).foregroundStyle(HG.muted)
        }
    }

    private func row(_ member: TeamBoard.Member, showModel: Bool) -> some View {
        let entry = member.entry
        let item = member.evidence
        let warning = !item.problem.isEmpty || !item.conflicts.isEmpty
        let tint = warning ? HG.bad : entry.displayStatus == .working ? HG.accentText : HG.muted
        return Button { selectedID = entry.sessionID ?? entry.id } label: {
            HStack(alignment: .top, spacing: 10) {
                Text(verbatim: String(item.owner)).type(.mono)
                    .foregroundStyle(hovered == entry.id ? HG.accentText : HG.ink)
                    .frame(width: 26, height: 26)
                    .background(hovered == entry.id ? HG.accentSoft : HG.raised, in: Circle())
                    .accessibilityLabel(Copy.AgentBoard.agent(item.owner))
                VStack(alignment: .leading, spacing: 5) {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 6) {
                            role(entry)
                            Spacer(minLength: 0)
                            state(entry, color: tint)
                        }
                        VStack(alignment: .leading, spacing: 3) { role(entry); state(entry, color: tint) }
                    }
                    if showModel { modelLabel(entry) }
                    if !item.summary.isEmpty {
                        Text(verbatim: item.summary)
                            .type(.small).foregroundStyle(warning ? HG.bad : item.result.isEmpty ? HG.muted : HG.ink)
                            .lineLimit(2).multilineTextAlignment(.leading)
                    }
                    HStack(spacing: 10) {
                        if !item.files.isEmpty && item.conflicts.isEmpty {
                            HStack(spacing: 5) {
                                IconView(.file, size: 14, color: HG.muted)
                                Text(verbatim: item.files.joined(separator: ", ")).type(.monoSmall).lineLimit(1)
                            }
                        }
                        if board.separate && board.sharedAccess == nil {
                            Text(item.readOnly ? Copy.Helpers.reader : Copy.AgentBoard.editing)
                        }
                        if !item.after.isEmpty {
                            Text(Copy.Helpers.after(item.after.map(String.init).joined(separator: ", ")))
                        }
                    }
                    .type(.label).foregroundStyle(HG.muted)
                }
                .padding(.top, 2)
                .frame(maxWidth: .infinity, alignment: .leading)
                Chevron(width: 5).foregroundStyle(hovered == entry.id ? HG.accentText : HG.dim).padding(.top, 8)
            }
            .padding(.horizontal, 16).padding(.vertical, 11)
            .contentShape(Rectangle())
            .background(hovered == entry.id ? HG.raised.opacity(0.55) : Color.clear)
        }
        .buttonStyle(.row)
        .onHover { inside in hovered = inside ? entry.id : nil }
        .accessibilityIdentifier("agents.member.\(item.owner)")
    }

    private func role(_ entry: AgentsPanelView.Entry) -> some View {
        Text(verbatim: entry.title).type(.smallStrong).foregroundStyle(HG.ink).multilineTextAlignment(.leading)
    }

    private func state(_ entry: AgentsPanelView.Entry, color: Color) -> some View {
        HStack(spacing: 5) {
            StatusMark(kind: entry.displayStatus, size: 14).accessibilityHidden(true)
            Text(verbatim: entry.phaseLabel).type(.label).foregroundStyle(color)
        }
    }

    private var messages: some View {
        let hidden = max(0, board.notes.count - 3)
        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 7) {
                IconView(.talk, size: 16, color: HG.muted)
                Text(Copy.Helpers.notes).type(.smallStrong).foregroundStyle(HG.ink)
                Text(verbatim: CountWords.number(board.notes.count)).type(.label).foregroundStyle(HG.muted)
            }
            .accessibilityElement(children: .combine).accessibilityAddTraits(.isHeader)
            if hidden > 0 {
                Button(showEarlier ? Copy.AgentBoard.latest : Copy.AgentBoard.earlier(hidden)) { showEarlier.toggle() }
                    .buttonStyle(.macQuiet(HG.accentText, .label))
            }
            ForEach(board.notes.dropFirst(showEarlier ? 0 : hidden)) { note in
                TeamNoteView(note: note)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 14)
        .accessibilityIdentifier("agents.messages")
    }
}

private struct TeamNoteView: View {
    let note: TeamBoard.Note
    @State private var expanded = false

    var body: some View {
        let long = note.text.count > 220 || note.text.prefix(220).filter({ $0.isNewline }).count > 3
        VStack(alignment: .leading, spacing: 5) {
            if !note.sender.isEmpty {
                HStack(spacing: 7) {
                    Text(verbatim: note.sender).type(.smallStrong).foregroundStyle(HG.accentText)
                    Text(verbatim: "→").type(.label).foregroundStyle(HG.dim)
                    Text(verbatim: note.recipient).type(.label).foregroundStyle(HG.muted)
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(Copy.AgentBoard.route(note.sender, note.recipient))
            }
            if note.challenge {
                Text(Copy.AgentBoard.challenge).type(.label).foregroundStyle(HG.bad)
            }
            Text(verbatim: note.text)
                .type(.small).foregroundStyle(HG.ink).lineLimit(!expanded && long ? 4 : nil)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            if long {
                Button(expanded ? Copy.Summary.less : Copy.Docs.showMore) { expanded.toggle() }
                    .buttonStyle(.macQuiet(HG.accentText, .label))
            }
        }
        .padding(.leading, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .leading) {
            Capsule().fill(note.challenge ? HG.bad : HG.accent.opacity(0.5)).frame(width: 2)
        }
        .accessibilityIdentifier("agents.message.\(note.id)")
    }
}

private struct TeamDetails: View {
    let item: TeamEvidence
    let phase: String
    let showChat: Bool
    let onOpen: (String) -> Void
    @State private var expanded = true

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            DisclosureGroup(isExpanded: $expanded) {
                ScrollView(.vertical, showsIndicators: true) {
                    VStack(alignment: .leading, spacing: 12) {
                        block(Copy.Helpers.result, item.result)
                        block(Copy.Helpers.task, item.assignment)
                        block(Copy.Helpers.overlap, item.conflicts.joined(separator: "\n"), warning: true)
                        block(Copy.Helpers.peerReview, item.review)
                        block(Copy.Helpers.response, item.reply)
                        block(Copy.Helpers.changedFiles, item.files.joined(separator: "\n"))
                        block(Copy.Helpers.notes, item.notes.joined(separator: "\n\n"))
                        block(Copy.Helpers.access, item.access)
                        block(Copy.Helpers.selection, item.selection)
                        block(Copy.Helpers.metadata, [item.reported, item.usage].filter { !$0.isEmpty }.joined(separator: "\n"))
                    }
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 6)
                }
                // A long saved report must scroll inside the disclosure, even without a live chat.
                .frame(maxHeight: showChat ? 285 : 393)
            } label: {
                let numbers = item.after.map(String.init).joined(separator: ", ")
                Text(verbatim: numbers.isEmpty ? phase : phase + ", " + Copy.Helpers.after(numbers))
                    .type(.smallStrong).foregroundStyle(HG.accentText)
            }
            if !item.problem.isEmpty { Text(verbatim: item.problem).type(.small).foregroundStyle(HG.bad) }
            if !item.decision.isEmpty {
                Rule()
                Text(verbatim: item.decision).type(.small).foregroundStyle(HG.muted)
            }
            if !item.combined.isEmpty {
                Button(Copy.Helpers.reviewCopy) { onOpen(item.combined) }
                    .buttonStyle(.macQuiet(HG.accentText, .small))
            } else if item.separate && !item.session.isEmpty && !item.files.isEmpty && !item.decision.isEmpty {
                Button(Copy.Helpers.pickCopy) { onOpen(item.session) }
                    .buttonStyle(.macQuiet(HG.accentText, .small))
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
    }

    @ViewBuilder private func block(_ title: String, _ text: String, warning: Bool = false) -> some View {
        if !text.isEmpty {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).type(.label).foregroundStyle(warning ? HG.bad : HG.dim)
                Text(verbatim: text).type(.small).foregroundStyle(HG.ink).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// Collaborating agents, swarms, and native sub-agents opened beside the conversation.
struct AgentsPanelView: View {
    struct SwarmWorker: Identifiable, Equatable {
        let id: String
        let name: String
        let task: String?
        let model: String?
        let status: StatusMark.Kind
    }

    struct Entry: Identifiable, Equatable {
        let id: String
        let helper: ToolCallItem
        let children: [ToolCallItem]
        let sessionID: String?
        let providerID: String
        let title: String
        let task: String?
        let model: String?
        let isSwarm: Bool
        let swarmTitle: String?
        let swarmWorkers: [SwarmWorker]

        let team: TeamEvidence?

        var modelLabel: String {
            let name = model ?? ProviderMark.displayName(for: providerID)
            guard let team, !team.effort.isEmpty else { return name }
            return name + ", " + team.effort
        }

        var phaseLabel: String {
            guard let team, !team.phase.isEmpty, displayStatus != .unfinished,
                  displayStatus != .failed else { return displayStatus.spoken }
            return team.phase
        }

        var activeCount: Int {
            if isSwarm {
                return swarmWorkers.filter { $0.status == .working }.count
            }
            return displayStatus == .working ? 1 : 0
        }

        var totalCount: Int {
            isSwarm ? max(1, swarmWorkers.count) : 1
        }

        var displayStatus: StatusMark.Kind {
            if let team {
                if !team.problem.isEmpty || team.phase == "Blocked" || team.phase == "Failed" { return .failed }
                if helper.status != .running { return StepWords.statusKind(helper) }
                switch team.phase {
                case "Waiting": return .waiting
                case "Ready": return .ready
                case "Reviewed": return .arrived
                default: break
                }
            }
            if isSwarm {
                if swarmWorkers.contains(where: { $0.status == .working }) { return .working }
                if swarmWorkers.contains(where: { $0.status == .failed }) { return .failed }
                if swarmWorkers.allSatisfy({ $0.status == .unfinished }) { return .unfinished }
                return .arrived
            }
            return StepWords.statusKind(helper)
        }
    }

    let messages: [ChatMessage]
    let parentAgentID: String
    let parentIsActive: Bool
    let parentSocket: SessionSocket?
    let client: APIClient?
    @Binding var selectedID: String?
    let onOpenInMain: (String) -> Void
    var precomputedEntries: [Entry]? = nil

    @State private var parentSteerDraft = ""
    @State private var isSteering = false

    private struct ToolFingerprint: Equatable {
        let id: String
        let name: String
        let parentCallID: String?
        let argumentsJSON: String
        let output: String?
        let status: ToolCallStatus
        let helperName: String?
    }

    private struct CacheKey: Equatable {
        let parentAgentID: String
        let parentIsActive: Bool
        let tools: [ToolFingerprint]
    }

    @MainActor private static var cachedKey: CacheKey?
    @MainActor private static var cachedEntries: [Entry] = []

    /// Skips re-parsing tool arguments on streaming text deltas or unrelated tool calls.
    @MainActor static func collectCached(
        from messages: [ChatMessage],
        parentAgentID: String = "",
        parentIsActive: Bool = false
    ) -> [Entry] {
        var tools: [ToolFingerprint] = []
        for message in messages {
            for tool in message.toolCalls {
                guard tool.name == "helper" || (tool.parentCallID?.isEmpty == false) else { continue }
                tools.append(ToolFingerprint(
                    id: tool.id,
                    name: tool.name,
                    parentCallID: tool.parentCallID,
                    argumentsJSON: tool.argumentsJSON,
                    output: tool.output,
                    status: tool.status,
                    helperName: tool.helperName
                ))
            }
        }
        let key = CacheKey(parentAgentID: parentAgentID, parentIsActive: parentIsActive, tools: tools)
        if cachedKey == key {
            return cachedEntries
        }
        let entries = collect(from: messages, parentAgentID: parentAgentID, parentIsActive: parentIsActive)
        cachedKey = key
        cachedEntries = entries
        return entries
    }

    static func workerStatus(
        toolStatus: ToolCallStatus,
        isKilled: Bool,
        explicitStatus: String?
    ) -> StatusMark.Kind {
        if isKilled { return .unfinished }
        if let raw = explicitStatus?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !raw.isEmpty {
            switch raw {
            case "working", "running", "active", "starting":
                return .working
            case "waiting", "pending", "pending_approval", "waiting_answer":
                return .waiting
            case "failed", "error":
                return .failed
            case "killed", "stopped", "unfinished", "cancelled", "canceled", "rejected":
                return .unfinished
            case "done", "completed", "complete", "arrived", "idle", "ready":
                return .arrived
            default:
                break
            }
        }
        switch toolStatus {
        case .running:
            return .working
        case .pendingApproval, .waitingAnswer:
            return .waiting
        case .error:
            return .failed
        case .rejected:
            return .unfinished
        case .completed:
            return .arrived
        }
    }

    static func collect(
        from messages: [ChatMessage],
        parentAgentID: String = "",
        parentIsActive: Bool = false
    ) -> [Entry] {
        _ = parentIsActive
        let tools = messages.flatMap(\.toolCalls)
        var childrenByParent: [String: [ToolCallItem]] = [:]
        var killedWorkersByParent: [String: Set<String>] = [:]
        var modelOverridesByParent: [String: [String: String]] = [:]
        for tool in tools {
            if let parent = tool.parentCallID, !parent.isEmpty, parent != tool.id {
                childrenByParent[parent, default: []].append(tool)
                if tool.name == "helper", tool.status != .error, tool.status != .rejected {
                    let args = tool.parsedArguments
                    if (args["kind"] as? String) == "swarm",
                       let target = (args["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                       !target.isEmpty {
                        let swarmAction = (args["swarm_action"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        if swarmAction == "kill" {
                            killedWorkersByParent[parent, default: []].insert(target)
                        } else if swarmAction == "model",
                                  let newModel = (args["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                                  !newModel.isEmpty {
                            modelOverridesByParent[parent, default: [:]][target] = newModel
                        }
                    }
                }
            }
        }
        let knownCanonicalProviders: Set<String> = ["antigravity", "claude", "codex", "local"]
        return tools.compactMap { tool in
            guard tool.name == "helper", tool.parentCallID == nil else { return nil }
            let args = tool.parsedArguments
            let kind = (args["kind"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let swarmAction = (args["swarm_action"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            if kind == "swarm", swarmAction != "add" {
                return nil
            }
            let sessionID = (args["session"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanSession = (sessionID?.isEmpty == false) ? sessionID : nil
            let rawAgent = (args["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let agent = (rawAgent?.isEmpty == false ? rawAgent : tool.helperName) ?? Copy.Screen.labelOtherAgent
            let team = TeamEvidence(args)
            let title = team.map { $0.role.isEmpty ? Copy.AgentBoard.agent($0.owner) : $0.role } ?? agent
            let rawTask = (args["task"] as? String ?? args["prompt"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let task = (rawTask?.isEmpty == false) ? rawTask : nil
            let displayModel = (args["model_name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let rawModel = displayModel?.isEmpty == false ? displayModel :
                (args["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let modelOverrides = modelOverridesByParent[tool.id] ?? [:]
            let baseModel = (rawModel?.isEmpty == false) ? rawModel : nil
            let model = modelOverrides[title] ?? baseModel
            let explicitProvider = StepWords.providerID(tool, fallback: nil)
            let finalProvider: String
            if let explicitProvider {
                let canonical = ProviderMark.canonicalID(for: explicitProvider)
                finalProvider = canonical.isEmpty ? ProviderMark.canonicalID(for: parentAgentID) : canonical
            } else if let rawAgent, knownCanonicalProviders.contains(ProviderMark.canonicalID(for: rawAgent)) {
                finalProvider = ProviderMark.canonicalID(for: rawAgent)
            } else {
                finalProvider = ProviderMark.canonicalID(for: parentAgentID)
            }
            let isSwarm = kind == "swarm" && swarmAction == "add"
            let rawSwarmTitle = (args["swarm_title"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let swarmTitle = (rawSwarmTitle?.isEmpty == false) ? rawSwarmTitle : nil
            let killedForParent = killedWorkersByParent[tool.id] ?? []
            let explicitSwarmStatus = (args["swarm_status"] as? String) ?? (args["status"] as? String)
            var workers: [SwarmWorker] = []
            if isSwarm {
                if let rawWorkers = args["swarm_workers"] as? [[String: Any]], !rawWorkers.isEmpty {
                    workers = rawWorkers.enumerated().map { idx, item in
                        let wname = (item["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "\(title)-\(idx + 1)"
                        let wtask = (item["task"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        let wmodel = (item["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        let wstatus = (item["status"] as? String) ?? explicitSwarmStatus
                        let isKilled = killedForParent.contains(wname) || killedForParent.contains(title)
                        let status = workerStatus(toolStatus: tool.status, isKilled: isKilled, explicitStatus: wstatus)
                        return SwarmWorker(
                            id: "\(tool.id)::\(wname)",
                            name: wname,
                            task: (wtask?.isEmpty == false) ? wtask : task,
                            model: modelOverrides[wname] ?? modelOverrides[title] ?? ((wmodel?.isEmpty == false) ? wmodel : baseModel),
                            status: status
                        )
                    }
                } else {
                    let isKilled = killedForParent.contains(title)
                    let status = workerStatus(toolStatus: tool.status, isKilled: isKilled, explicitStatus: explicitSwarmStatus)
                    workers = [SwarmWorker(id: "\(tool.id)::\(title)", name: title, task: task, model: model, status: status)]
                }
            }
            return Entry(
                id: tool.id,
                helper: tool,
                children: childrenByParent[tool.id] ?? [],
                sessionID: cleanSession,
                providerID: finalProvider,
                title: title,
                task: task,
                model: model,
                isSwarm: isSwarm,
                swarmTitle: swarmTitle,
                swarmWorkers: workers,
                team: team
            )
        }
    }

    private var entries: [Entry] {
        precomputedEntries ?? Self.collectCached(from: messages, parentAgentID: parentAgentID, parentIsActive: parentIsActive)
    }

    private func activeEntry(in list: [Entry]) -> Entry? {
        guard let selectedID else { return nil }
        return list.first { entry in
            entry.id == selectedID
                || entry.sessionID == selectedID
                || entry.swarmWorkers.contains { $0.id == selectedID }
        }
    }

    private func activeWorker(in entry: Entry) -> SwarmWorker? {
        guard let selectedID, entry.isSwarm else { return nil }
        return entry.swarmWorkers.first { $0.id == selectedID }
    }

    var body: some View {
        let list = entries
        if let entry = activeEntry(in: list) {
            detailView(entry, worker: activeWorker(in: entry), showBack: true)
        } else if let directSession = selectedID {
            childSessionView(sessionID: directSession, title: Copy.Agents.name, providerID: parentAgentID, showBack: !list.isEmpty)
        } else if list.isEmpty {
            Text(Copy.Screen.labelOtherAgent)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .padding(20)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else {
            let activeTotal = list.reduce(0) { $0 + $1.activeCount }
            let totalAgents = list.reduce(0) { $0 + $1.totalCount }
            let providerCounts = Self.providerBreakdown(for: list)
            let swarmEntries = list.filter(\.isSwarm)
            let regularEntries = list.filter { !$0.isSwarm && $0.team == nil }
            listBody(
                activeTotal: activeTotal,
                totalAgents: totalAgents,
                providerCounts: providerCounts,
                teams: TeamBoard.groups(list),
                swarmEntries: swarmEntries,
                regularEntries: regularEntries
            )
        }
    }

    private static func providerBreakdown(for list: [Entry]) -> [(id: String, count: Int)] {
        var counts: [String: Int] = [:]
        for entry in list {
            counts[entry.providerID, default: 0] += entry.totalCount
        }
        return counts
            .map { (id: $0.key, count: $0.value) }
            .sorted { $0.count > $1.count || ($0.count == $1.count && $0.id < $1.id) }
    }

    private func listBody(
        activeTotal: Int,
        totalAgents: Int,
        providerCounts: [(id: String, count: Int)],
        teams: [TeamBoard],
        swarmEntries: [Entry],
        regularEntries: [Entry]
    ) -> some View {
        let grouped = Dictionary(grouping: swarmEntries) { $0.swarmTitle ?? Copy.Helpers.swarm }
        let groupTitles = grouped.keys.sorted()
        return VStack(alignment: .leading, spacing: 0) {
            if teams.isEmpty || !swarmEntries.isEmpty || !regularEntries.isEmpty {
                summaryBar(activeTotal: activeTotal, totalAgents: totalAgents, providerCounts: providerCounts)
                Rule()
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(teams) { team in
                        TeamBoardView(board: team, selectedID: $selectedID, onOpen: onOpenInMain)
                        Rule()
                    }
                    ForEach(groupTitles, id: \.self) { groupTitle in
                        swarmGroupView(title: groupTitle, entries: grouped[groupTitle] ?? [])
                    }
                    if !regularEntries.isEmpty {
                        if !swarmEntries.isEmpty {
                            Text(Copy.Helpers.agents)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .padding(.horizontal, 16)
                                .padding(.top, 12)
                                .padding(.bottom, 4)
                        }
                        ForEach(Array(regularEntries.enumerated()), id: \.element.id) { index, entry in
                            if index > 0 { Rule() }
                            entryRow(entry)
                        }
                    }
                }
            }
        }
    }

    private func swarmGroupView(title: String, entries group: [Entry]) -> some View {
        let groupWorkers = group.flatMap(\.swarmWorkers)
        let groupActive = groupWorkers.filter { $0.status == .working }.count
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                StatusMark(kind: groupActive > 0 ? .working : .arrived)
                Text(title).type(.smallStrong).foregroundStyle(HG.ink)
                Spacer(minLength: 0)
                Text(groupActive > 0 ? Copy.Helpers.workingOf(groupActive, groupWorkers.count) : Copy.Helpers.workers(groupWorkers.count))
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 9)
            .background(HG.raised.opacity(0.6))
            ForEach(group) { entry in
                ForEach(entry.swarmWorkers) { worker in
                    Rule()
                    workerRow(entry: entry, worker: worker)
                }
            }
            Rule()
        }
    }

    private func summaryBar(
        activeTotal: Int,
        totalAgents: Int,
        providerCounts: [(id: String, count: Int)]
    ) -> some View {
        HStack(spacing: 10) {
            if activeTotal > 0 {
                StatusMark(kind: .working)
                Text(Copy.Helpers.workingTotal(activeTotal, totalAgents))
                    .type(.smallStrong)
                    .foregroundStyle(HG.ink)
            } else {
                Text(Copy.Helpers.count(totalAgents))
                    .type(.smallStrong)
                    .foregroundStyle(HG.ink)
            }
            Spacer(minLength: 0)
            HStack(spacing: 6) {
                ForEach(providerCounts, id: \.id) { item in
                    HStack(spacing: 4) {
                        ProviderMark(providerID: item.id, size: 12)
                        Text("\(item.count)")
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(HG.raised, in: Capsule())
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private func workerRow(entry: Entry, worker: SwarmWorker) -> some View {
        Button { selectedID = worker.id } label: {
            HStack(alignment: .top, spacing: 10) {
                StatusMark(kind: worker.status).padding(.top, 4)
                ProviderMark(providerID: entry.providerID, size: 15).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(worker.name).type(.smallStrong).foregroundStyle(HG.ink).lineLimit(1)
                        Text(ProviderMark.displayName(for: entry.providerID)).type(.label).foregroundStyle(HG.dim)
                        if let model = worker.model {
                            Text(model).type(.label).foregroundStyle(HG.muted).lineLimit(1)
                        }
                    }
                    if let task = worker.task {
                        Text(task).type(.small).foregroundStyle(HG.muted).lineLimit(2)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func entryRow(_ entry: Entry) -> some View {
        Button { selectedID = entry.sessionID ?? entry.id } label: {
            HStack(alignment: .top, spacing: 10) {
                StatusMark(kind: entry.displayStatus).padding(.top, 4)
                ProviderMark(providerID: entry.providerID, size: 15).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    Text(entry.title)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                    HStack(spacing: 6) {
                        Text(entry.model ?? ProviderMark.displayName(for: entry.providerID))
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .lineLimit(1)
                        if entry.sessionID != nil {
                            Text(Copy.Helpers.interactive)
                                .type(.label)
                                .foregroundStyle(HG.accentText)
                        }
                        if !entry.children.isEmpty {
                            Text(Copy.Helpers.followUps(entry.children.count))
                                .type(.label)
                                .foregroundStyle(HG.dim)
                        }
                    }
                    if let task = entry.task {
                        Text(task)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func detailView(_ entry: Entry, worker: SwarmWorker?, showBack: Bool) -> some View {
        let headerTitle = worker?.name ?? entry.title
        let headerStatus = worker?.status ?? entry.displayStatus
        let headerTask = worker?.task ?? entry.task
        let visibleChildren: [ToolCallItem] = {
            guard let worker else { return entry.children }
            return entry.children.filter { child in
                if child.helperName == worker.name { return true }
                let target = (child.parsedArguments["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                return target == worker.name
            }
        }()
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                if showBack {
                    IconButton(.back, Copy.AgentBoard.back) { selectedID = nil }
                }
                StatusMark(kind: headerStatus)
                ProviderMark(providerID: entry.providerID, size: 15)
                VStack(alignment: .leading, spacing: 1) {
                    Text(headerTitle)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                    let subtitle = worker?.model ?? entry.modelLabel
                    if subtitle != headerTitle {
                        Text(verbatim: subtitle)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                if let sessionID = entry.sessionID {
                    Button(Copy.Helpers.openInMain) { onOpenInMain(sessionID) }
                        .buttonStyle(.macQuiet(HG.accentText, .small))
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            Rule()

            if let team = entry.team {
                TeamDetails(item: team, phase: entry.phaseLabel, showChat: client != nil && entry.sessionID != nil,
                            onOpen: onOpenInMain).id(entry.id)
                Rule()
            }
            if let sessionID = entry.sessionID, let client {
                ChildAgentChatView(sessionID: sessionID, client: client, onOpenInMain: { onOpenInMain(sessionID) })
                    .id(sessionID)
            } else if entry.team != nil && visibleChildren.isEmpty {
                Spacer(minLength: 0)
                if let parentSocket {
                    parentSteerComposer(entry: entry, worker: worker, parentSocket: parentSocket)
                }
            } else {
                VStack(alignment: .leading, spacing: 0) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            if let task = headerTask, entry.team == nil {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(Copy.Helpers.task).type(.label).foregroundStyle(HG.dim)
                                    Text(verbatim: task)
                                        .type(.small)
                                        .foregroundStyle(HG.ink)
                                        .textSelection(.enabled)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                            if !visibleChildren.isEmpty {
                                VStack(alignment: .leading, spacing: 8) {
                                    Text(Copy.Helpers.activity).type(.label).foregroundStyle(HG.dim)
                                    ForEach(visibleChildren) { child in
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(verbatim: StepWords.helperLabel(child) ?? StepWords.describe(child).plain)
                                                .type(.smallStrong)
                                                .foregroundStyle(HG.ink)
                                            if let task = StepWords.askedTask(child) {
                                                Text(verbatim: task)
                                                    .type(.small)
                                                    .foregroundStyle(HG.muted)
                                                    .textSelection(.enabled)
                                                    .fixedSize(horizontal: false, vertical: true)
                                            }
                                            if let out = StepWords.readableOutput(child) {
                                                OutputBox(text: out, isRunning: child.status == .running, isBad: child.status == .error, wraps: true)
                                            }
                                        }
                                        .padding(10)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(HG.raised, in: RoundedRectangle(cornerRadius: 8))
                                    }
                                }
                            }
                            if entry.team == nil, let output = StepWords.readableOutput(entry.helper) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(Copy.Helpers.result).type(.label).foregroundStyle(HG.dim)
                                    OutputBox(text: output, isRunning: entry.helper.status == .running, isBad: entry.helper.status == .error, wraps: true)
                                }
                            }
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if let parentSocket {
                        Rule()
                        parentSteerComposer(entry: entry, worker: worker, parentSocket: parentSocket)
                    }
                }
            }
        }
    }

    private func parentSteerComposer(entry: Entry, worker: SwarmWorker?, parentSocket: SessionSocket) -> some View {
        let targetName = worker?.name ?? entry.title
        let send: () -> Void = {
            let text = parentSteerDraft.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty, !isSteering else { return }
            let routed = entry.isSwarm ? "@\(targetName) \(text)" : "Message \(targetName): \(text)"
            parentSteerDraft = ""
            isSteering = true
            Task {
                defer { isSteering = false }
                if parentSocket.agentState.canSteer {
                    _ = await parentSocket.sendSteer(content: routed, mode: .queue)
                } else {
                    _ = await parentSocket.sendMessage(content: routed, images: [])
                }
            }
        }
        return HStack(spacing: 8) {
            TextField(Copy.Helpers.askParent(targetName), text: $parentSteerDraft)
                .textFieldStyle(.plain)
                .type(.small)
                .onSubmit(send)
            SendButton(label: Copy.Helpers.send, action: send)
                .disabled(parentSteerDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || isSteering)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(HG.raised.opacity(0.5))
    }

    private func childSessionView(sessionID: String, title: String, providerID: String, showBack: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                if showBack {
                    IconButton(.back, Copy.AgentBoard.back) { selectedID = nil }
                }
                ProviderMark(providerID: providerID, size: 15)
                Text(title).type(.smallStrong).foregroundStyle(HG.ink).lineLimit(1)
                Spacer(minLength: 0)
                Button(Copy.Helpers.openInMain) { onOpenInMain(sessionID) }
                    .buttonStyle(.macQuiet(HG.accentText, .small))
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            Rule()
            if let client {
                ChildAgentChatView(sessionID: sessionID, client: client, onOpenInMain: { onOpenInMain(sessionID) })
                    .id(sessionID)
            }
        }
    }
}

/// Live streaming message view backed by a child session's own WebSocket.
private struct ChildAgentChatView: View {
    let sessionID: String
    let client: APIClient
    let onOpenInMain: () -> Void

    @StateObject private var socket: SessionSocket
    @State private var draft = ""
    @State private var isSending = false
    @State private var isAtBottom = true

    init(sessionID: String, client: APIClient, onOpenInMain: @escaping () -> Void) {
        self.sessionID = sessionID
        self.client = client
        self.onOpenInMain = onOpenInMain
        _socket = StateObject(wrappedValue: SessionSocket(sessionID: sessionID, apiClient: client))
    }

    var body: some View {
        VStack(spacing: 0) {
            if !socket.pendingApprovals.isEmpty || !socket.pendingQuestions.isEmpty {
                HStack(spacing: 8) {
                    StatusMark(kind: .waiting)
                    Text(Copy.List.needsYou)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Button(Copy.Helpers.openInMain, action: onOpenInMain)
                        .buttonStyle(.macQuiet(HG.accentText, .small))
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .background(HG.accentSoft)
                Rule()
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        if socket.messages.isEmpty, socket.agentState.isActive {
                            HStack(spacing: 8) {
                                StatusMark(kind: .working)
                                Text(Copy.Helpers.working).type(.small).foregroundStyle(HG.muted)
                            }
                            .padding(.vertical, 8)
                        }
                        ForEach(socket.messages) { msg in
                            let body = msg.content.trimmingCharacters(in: .whitespacesAndNewlines)
                            if !body.isEmpty || !msg.toolCalls.isEmpty {
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(msg.role == .user ? Copy.Helpers.you : Copy.Helpers.agent)
                                        .type(.label)
                                        .foregroundStyle(HG.dim)
                                    if !body.isEmpty {
                                        if msg.role == .assistant {
                                            MessageText(text: body)
                                                .equatable()
                                        } else {
                                            Text(verbatim: body)
                                                .type(.small)
                                                .foregroundStyle(HG.ink)
                                                .textSelection(.enabled)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                    }
                                    if !msg.toolCalls.isEmpty {
                                        Text(Copy.Helpers.steps(msg.toolCalls.count))
                                            .type(.label)
                                            .foregroundStyle(HG.muted)
                                    }
                                }
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(msg.role == .user ? HG.accentSoft : HG.raised, in: RoundedRectangle(cornerRadius: 8))
                            }
                        }
                        if let error = socket.lastError, !error.isEmpty {
                            Text(error).type(.small).foregroundStyle(HG.bad)
                        }
                        Color.clear
                            .frame(height: 1)
                            .id("bottom")
                    }
                    .padding(14)
                    .onGeometryChange(for: Bool.self) { geo in
                        guard let seen = geo.bounds(of: .scrollView(axis: .vertical)) else { return true }
                        return geo.size.height - seen.maxY < 60
                    } action: { isAtBottom = $0 }
                }
                .onChange(of: socket.streamRevision) { _, _ in
                    if isAtBottom {
                        proxy.scrollTo("bottom", anchor: .bottom)
                    }
                }
                .onChange(of: socket.messages.count) { _, _ in
                    if isAtBottom {
                        proxy.scrollTo("bottom", anchor: .bottom)
                    }
                }
            }
            Rule()
            HStack(spacing: 8) {
                TextField(Copy.Helpers.chat, text: $draft)
                    .textFieldStyle(.plain)
                    .type(.small)
                    .onSubmit(send)
                if socket.agentState.isActive {
                    IconButton(.stop, Copy.Screen.labelStop) {
                        Task { await socket.stopGeneration() }
                    }
                }
                SendButton(label: socket.agentState.canSteer ? Copy.Helpers.queue : Copy.Helpers.send, action: send)
                    .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || isSending)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(HG.raised.opacity(0.5))
        }
        .task(id: sessionID) {
            socket.start()
        }
        .onDisappear {
            socket.disconnect()
        }
    }

    private func send() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !isSending else { return }
        draft = ""
        isSending = true
        Task {
            defer { isSending = false }
            if socket.agentState.canSteer {
                _ = await socket.sendSteer(content: text, mode: .queue)
            } else {
                _ = await socket.sendMessage(content: text, images: [])
            }
        }
    }
}
