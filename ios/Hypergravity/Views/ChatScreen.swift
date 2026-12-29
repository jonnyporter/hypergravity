import SwiftUI

/// One session: what was said, what it did, and the field to answer in.
struct ChatScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @FocusState private var isTyping: Bool
    @Environment(\.windowFit) private var fit
    @State private var height: CGFloat = 800
    @AppStorage(ConversationDisplay.quietKey) private var quietSteps = false
    @State private var showsReach = false
    @State private var showsTip = false
    @State private var cameFromBackground = false
    @State private var isResettingCare = false
    @State private var resetCareError: String?
    @State private var workersSupported = false
    @State private var offersPreview = false
    @State private var suggestions: [GuestSuggestion] = []
    @State private var suggestionBusyID: String?
    @State private var suggestionProblems: [String: String] = [:]
    @State private var loadedMove: SessionMove?
    @State private var hasLoadedMove = false
    @State private var lastMoveReply: SessionMove?
    @State private var isForking = false
    @State private var forkProblem: String?
    @State private var editsGoal = false
    /// A finished plan leaves the head. The menu brings it back.
    @State private var showsPlan = false
    @State private var showsShareSheet = false
    @State private var showsMoveSheet = false
    @State private var showsAgentsSheet = false
    @State private var selectedAgentID: String?
    @State private var setupStrip = SetupStripState()
    @State private var isRetryingSetup = false
    @State private var setupError: String?
    @State private var setupGeneration: UInt64 = 0

    private var isOnTop: Bool { navigator.path.last == .chat(chat) }

    private var showsComposer: Bool {
        isOnTop && isWritableHere && !showsTip && !showsShareSheet && !showsMoveSheet && !showsAgentsSheet && !showsReach
            && !isResettingCare && navigator.workersSheet == nil && presentedTerminal.wrappedValue == nil
    }

    /// While the keyboard is open on a small phone, or with very large text.
    private var isTight: Bool { isTyping && (typeSize.isAccessibilitySize || fit.across || height < 440) }

    private var planSteps: [PlanStep] {
        chat.socket.planSteps.isEmpty ? chat.session.planSteps : chat.socket.planSteps
    }

    private var canSplitPlan: Bool {
        GroupViewState.canSplitPlan(
            isWorkersSupported: workersSupported,
            hasGroup: chat.work?.group != nil,
            planStepCount: PlanProgress.open(planSteps),
            isGitRepo: chat.changesResponse?.isGitRepo
        )
    }

    private var presentedWorkersSheet: Binding<WorkersSheetTarget?> {
        Binding(
            get: { isOnTop ? navigator.workersSheet : nil },
            set: { next in
                if next == nil { navigator.closeWorkersSheet() }
            }
        )
    }

    private var activeMove: SessionMove? {
        hasLoadedMove ? loadedMove : chat.session.move
    }

    private var isWritableHere: Bool {
        if hasLoadedMove {
            return loadedMove?.isWritable() ?? true
        }
        return activeMove?.isWritable() ?? chat.session.isWritableHere
    }

    private var showsShareAction: Bool {
        PlacesScreenState.showsShareAction(
            guestsSupport: appState.guestsSupport,
            rights: appState.deviceRights
        )
    }

    private var showsMoveAction: Bool {
        PlacesScreenState.showsMoveAction(
            placesSupport: appState.placesSupport,
            places: appState.places,
            rights: appState.deviceRights,
            isWritableHere: isWritableHere
        )
    }

    private var showsForkAction: Bool {
        PlacesScreenState.showsForkAction(
            move: activeMove,
            rights: appState.deviceRights
        )
    }

    /// Nothing agreed yet has no line of its own, so it is written down from the menu.
    private var offersGoal: Bool { !chat.agreed.isUnsupported && chat.agreed.agreed != nil }

    private var guestWaitingCountForSession: Int {
        appState.guestLinks
            .filter { $0.sessionID == chat.session.id && !$0.isRevoked }
            .reduce(0) { $0 + $1.waitingSuggestions }
    }

    private var pendingSuggestions: [GuestSuggestion] {
        GuestSuggestionState.pending(from: suggestions, support: appState.guestsSupport)
    }

    private var handoverTargetName: String {
        let raw = HandOverTranscriptLine.activeTargetAgentID(running: chat.running, work: chat.work)
        return raw.isEmpty ? Copy.Screen.labelAnotherAgent : RaceViewState.displayName(for: raw, in: appState.agents, device: .phone)
    }

    var body: some View {
        let look = WorkSteps.Look(chat.work, isHere: isOnTop && scenePhase == .active && !showsReach && !showsTip)
        VStack(spacing: 0) {
            readingPane
            controls
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
        .screen()
        .environment(\.isMacInReach, chat.isInReach)
        .onAppear { chat.open() }
        .task(id: "\(appState.pairingGeneration)-\(chat.isInReach)") { await chat.socket.loadComputer() }
        .hiddenInPictures(chat.socket.computer.steps.contains { $0.pictures.best != nil })
        .onChange(of: showsComposer) { _, visible in
            if !visible { chat.voice.cancelAll() }
        }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .background:
                cameFromBackground = true
                chat.socket.handleBackground()
            case .active:
                // From the background the whole app connects anew, and this session with it.
                if cameFromBackground { cameFromBackground = false } else { Task { await chat.socket.handleForegroundResume() } }
            default: break
            }
        }
        .onChange(of: appState.networkGeneration) { _, _ in
            chat.socket.reconnectNow()
            Task {
                await appState.refreshTerminalSupport(sessionID: chat.session.id)
                await refreshSetup()
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            setupGeneration &+= 1
            setupStrip = SetupStripState()
            isRetryingSetup = false
            setupError = nil
        }
        .task(id: "\(chat.session.id)-\(appState.pairingGeneration)") {
            await appState.refreshTerminalSupport(sessionID: chat.session.id)
            await refreshSetup()
        }
        .task(id: "\(scenePhase == .active && isOnTop)-\(setupStrip.status?.state.rawValue ?? "")-\(setupStrip.isSupported)-\(appState.pairingGeneration)") {
            guard scenePhase == .active, isOnTop, setupStrip.isSupported, setupStrip.status?.state == .running else {
                return
            }
            while !Task.isCancelled, setupStrip.isSupported, setupStrip.status?.state == .running {
                try? await Task.sleep(for: .seconds(2))
                guard !Task.isCancelled else { return }
                await refreshSetup()
            }
        }
        .fullScreenCover(item: presentedTerminal) { target in
            TerminalScreen(chat: chat, initialTabID: target.initialTabID)
                .environmentObject(appState)
                .environmentObject(navigator)
        }
        .onChange(of: tipJar.shouldPresentTipPrompt) { _, _ in offerTip() }
        .onChange(of: isOnTop) { _, _ in offerTip() }
        .onChange(of: isOnTop && !showsReach, initial: true) { _, isWatched in chat.isWatched = isWatched }
        .task(id: look) {
            guard look.isDue else { return }
            try? await Task.sleep(for: WorkSteps.glance)
            if !Task.isCancelled { await chat.steps.look(at: chat.work) }
        }
        .task(id: "\(appState.pairingGeneration)-\(appState.networkGeneration)-\(scenePhase == .active)-\(chat.session.id)") {
            guard scenePhase == .active else { return }
            let support = await chat.client.probeWorkers()
            if support != .unavailable {
                workersSupported = (support == .supported)
            }
            await refreshPlacesAndGuestsForSession()
            // Offered only where something can open: an app of this project is running.
            if let answer = try? await chat.client.fetchPreviewStatus(sessionID: chat.session.id) {
                offersPreview = answer.isSupported && answer.value?.projectPorts.isEmpty == false
            }
        }
        .onChange(of: guestWaitingCountForSession) { _, _ in
            guard scenePhase == .active, appState.guestsSupport == .supported else { return }
            Task { await refreshSessionDetailExtras() }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            workersSupported = false
            suggestions = []
            suggestionBusyID = nil
            suggestionProblems = [:]
            loadedMove = nil
            hasLoadedMove = false
            lastMoveReply = nil
            isForking = false
            forkProblem = nil
            showsShareSheet = false
            showsMoveSheet = false
            showsAgentsSheet = false
            selectedAgentID = nil
        }
        // A sheet does not always inherit these, and would crash without them.
        .sheet(item: $chat.sideQuestion) { side in
            SideQuestionSheet(client: chat.client, sessionID: chat.session.id, question: side.text)
        }
        .sheet(isPresented: $showsReach) { ReachSheet(chat: chat).environmentObject(navigator) }
        .sheet(isPresented: $showsTip, onDismiss: tipJar.dismissPrompt) { TipScreen().environmentObject(tipJar) }
        .sheet(isPresented: $showsShareSheet) {
            GuestShareSheet(sessionID: chat.session.id, sessionTitle: chat.session.title)
                .environmentObject(appState)
        }
        .sheet(isPresented: $showsMoveSheet) {
            MoveSessionSheet(
                session: chat.session,
                isWorking: chat.isWorking,
                heldBy: activeMove?.heldBy
            ) { reply, targetID in
                let move = PlacesScreenState.moveFromResponse(
                    reply,
                    fallbackSessionID: chat.session.id,
                    fallbackTargetID: targetID
                )
                loadedMove = move
                lastMoveReply = move.missingEnvKeys.isEmpty ? nil : move
                hasLoadedMove = true
                Task { await refreshSessionDetailExtras() }
            }
            .environmentObject(appState)
        }
        .sheet(isPresented: $showsAgentsSheet) {
            AgentsSheet(chat: chat, selectedID: $selectedAgentID)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        }
        .sheet(item: presentedWorkersSheet) { target in
            WorkersSheetHost(target: target, chat: chat)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        }
        .onChange(of: chat.work?.outsideRead) { _, sources in
            if sources?.isEmpty != false { resetCareError = nil }
        }
    }

    private func refreshPlacesAndGuestsForSession() async {
        async let identityTask: Void = appState.refreshDeviceIdentity()
        if appState.placesSupport == .unknown {
            await appState.refreshPlaces()
        }
        if appState.guestsSupport == .unknown {
            await appState.refreshGuestLinks()
        }
        await identityTask
        if appState.guestsSupport == .supported || appState.placesSupport == .supported {
            await refreshSessionDetailExtras()
        }
    }

    private func refreshSessionDetailExtras() async {
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        do {
            let detail = try await client.fetchSessionDetail(id: chat.session.id)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            suggestions = detail.suggestions
            let merged = PlacesScreenState.mergedMove(
                detailMove: detail.move,
                lastMoveResponse: lastMoveReply
            )
            loadedMove = merged
            hasLoadedMove = true
            if detail.move == nil || !(detail.move?.missingEnvKeys.isEmpty ?? true) {
                lastMoveReply = nil
            }
        } catch {
            // Keep existing suggestions/move state on transient failures.
            return
        }
    }

    private func handleSuggestion(_ suggestion: GuestSuggestion, action: SuggestionAction) async {
        guard suggestionBusyID == nil else { return }
        suggestionBusyID = suggestion.id
        suggestionProblems[suggestion.id] = nil
        defer { suggestionBusyID = nil }
        switch await appState.decideSuggestion(
            sessionID: chat.session.id,
            suggestionID: suggestion.id,
            action: action
        ) {
        case let .updated(updated):
            suggestions.removeAll { $0.id == suggestion.id }
            appState.decrementWaitingSuggestions(
                sessionID: chat.session.id,
                guestID: updated.guestID ?? suggestion.guestID
            )
            await appState.refreshGuestLinks()
            if action == .accept {
                await chat.socket.refreshNow()
            }
        case .unsupported:
            suggestions = []
        case let .failed(message):
            if !message.isEmpty {
                suggestionProblems[suggestion.id] = message
            }
        }
    }

    private func forkSessionHere() async {
        guard !isForking else { return }
        isForking = true
        forkProblem = nil
        defer { isForking = false }
        switch await appState.reclaimSession(id: chat.session.id) {
        case let .updated(reply):
            if let newID = reply.newSessionID, !newID.isEmpty {
                navigator.openSession(id: newID, in: appState, tipJar: tipJar)
            } else {
                await refreshSessionDetailExtras()
            }
        case .unsupported:
            forkProblem = Copy.Places.olderHelper
        case let .failed(message):
            if !message.isEmpty { forkProblem = message }
        }
    }

    private var presentedTerminal: Binding<TerminalLaunchTarget?> {
        Binding(
            get: {
                guard let target = navigator.terminalTarget, target.sessionID == chat.session.id else {
                    return nil
                }
                return target
            },
            set: { next in
                if next == nil, navigator.terminalTarget?.sessionID == chat.session.id {
                    navigator.closeTerminal()
                }
            }
        )
    }

    private func refreshSetup() async {
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        setupGeneration &+= 1
        let token = setupGeneration
        do {
            let result = try await client.fetchSessionSetupStatus(sessionID: chat.session.id)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  setupGeneration == token else { return }
            if result.isSupported {
                setupStrip.update(result.status)
            } else {
                setupStrip.markUnsupported()
                setupError = nil
            }
        } catch {
            // Keep the last verified setup state on transient errors.
            return
        }
    }

    private func retrySetup() async {
        guard !isRetryingSetup else { return }
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        isRetryingSetup = true
        setupError = nil
        defer { isRetryingSetup = false }
        do {
            let updated = try await client.retrySessionSetup(
                sessionID: chat.session.id,
                trustHashes: SetupRetryDecision.requestBody().trustHashes
            )
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            setupStrip.update(updated)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            setupStrip.markUnsupported()
            setupError = nil
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            setupError = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func resetCare() async {
        guard !isResettingCare else { return }
        isResettingCare = true
        resetCareError = nil
        defer { isResettingCare = false }
        let expectedGeneration = appState.pairingGeneration
        let client = chat.client
        do {
            let updated = try await client.resetCare(sessionID: chat.session.id)
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            if let updated {
                chat.socket.take(updated)
            } else {
                await chat.socket.refreshNow()
            }
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            resetCareError = Copy.Tools.updateMac
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            resetCareError = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func offerTip() {
        // Nobody is asked for something that the App Store does not have.
        guard tipJar.shouldPresentTipPrompt, !tipJar.hasDonated, !tipJar.products.isEmpty, isOnTop, !showsReach, !chat.isWorking else { return }
        showsTip = true
    }

    private var readingPane: some View {
        VStack(spacing: 0) {
            head
            if !isTight, setupStrip.isVisible {
                SetupStatusStrip(
                    strip: setupStrip,
                    isRetrying: isRetryingSetup,
                    isInReach: chat.isInReach,
                    error: setupError,
                    onOpenOutput: {
                        navigator.openTerminal(for: chat, tabID: setupStrip.status?.terminalID)
                    },
                    onRetry: {
                        Task { await retrySetup() }
                    },
                    onDismiss: {
                        setupError = nil
                        setupStrip.dismiss()
                    }
                )
            }
            if !isTight, !chat.agreed.isUnsupported, let agreed = chat.agreed.agreed, !agreed.isEmpty || !agreed.failedTries.isEmpty {
                AgreedStrip(agreed: chat.agreed, isInReach: chat.isInReach, onEdit: chat.voice.cancelAll)
            }
            if !isTight {
                if let move = activeMove {
                    MoveStatusBanner(
                        move: move,
                        rights: appState.deviceRights,
                        places: appState.places,
                        isForking: isForking,
                        problem: forkProblem,
                        onFork: { Task { await forkSessionHere() } }
                    )
                }
                if chat.running == .switch || chat.running == .cleanSwitch {
                    HandingOverBanner(
                        targetName: handoverTargetName,
                        step: HandOverTranscriptLine.activeStep(running: chat.running, work: chat.work)
                    )
                } else if HandOverTranscriptLine.shouldShowStandaloneBanner(
                    messages: chat.socket.messages,
                    handover: chat.work?.handover
                ), let handover = chat.work?.handover {
                    HandOverNoticeLine(handover: handover, agents: appState.agents)
                }
                if chat.work?.race != nil || chat.work?.group != nil {
                    workersContextStrip
                }
            }
            Conversation(chat: chat, write: { isTyping = true }, onResetCare: { Task { await resetCare() } })
                .environment(\.openAgentsPanel) { toolID in
                    selectedAgentID = toolID
                    showsAgentsSheet = true
                }
        }
    }

    private var controls: some View {
        VStack(spacing: 0) {
            if !isTight {
                PendingCommentsStrip(count: chat.pendingComments.count) {
                    chat.openChangesAtFirstComment()
                    navigator.open(.chatChanges(chat))
                }
                if !pendingSuggestions.isEmpty {
                    GuestSuggestionsStrip(
                        suggestions: pendingSuggestions,
                        rights: appState.deviceRights,
                        support: appState.guestsSupport,
                        isWritableHere: isWritableHere,
                        busyID: suggestionBusyID,
                        problems: suggestionProblems,
                        onAccept: { suggestion in
                            Task { await handleSuggestion(suggestion, action: .accept) }
                        },
                        onDismiss: { suggestion in
                            Task { await handleSuggestion(suggestion, action: .dismiss) }
                        }
                    )
                }
                QuickAnswerStrip(chat: chat)
            }
            if let source = chat.linkSource {
                HStack {
                    Text(source).type(.small).foregroundStyle(HG.muted)
                    Button(GlanceCopy.linkClear) { chat.draft = ""; chat.linkSource = nil }
                        .buttonStyle(.quiet(HG.accentText))
                }.padding(.horizontal, Space.side)
            }
            QuoteLinks(text: chat.draft, socket: chat.socket) { chat.jump(to: $0) }
            ComposerBar(chat: chat, showsReach: $showsReach, isTyping: $isTyping, isTight: isTight)
                .disabled(!isWritableHere)
                .opacity(isWritableHere ? 1 : 0.6)
                // It takes what it needs, the conversation gets the rest.
                .layoutPriority(1)
        }
        .frame(maxWidth: ScreenWidth.column)
        .layoutPriority(1)
    }

    private var conversationTitle: some View {
        // Both lines together are what a finger touches, so they need no room of their own below them.
        Button {
            navigator.open(.project(ProjectWork.projectPath(of: chat.session)))
        } label: {
            VStack(alignment: .leading, spacing: 1) {
                SessionHeading(title: chat.session.title, mode: chat.session.agentMode)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(typeSize.isAccessibilitySize ? 2 : 1)
                ViewThatFits(in: .horizontal) {
                    Text(place(appState.name(chat.session.worker)))
                    // The box below names the model as well.
                    Text(place(agentName))
                }
                .type(.label)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits([.isButton, .isHeader])
        .accessibilityHint(Copy.Project.openProject)
    }

    private var head: some View {
        let facts = chat.work.map(WorkFact.all) ?? []
        return VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 8) {
                BackButton { navigator.back() }
                if !typeSize.isAccessibilitySize || isTight { conversationTitle }
                else { Spacer(minLength: 0) }
                // Otherwise it is the first of the facts.
                if facts.isEmpty { changes }
                sessionMenu
            }
            .padding(.leading, 12)
            .padding(.trailing, Space.side)
            .padding(.top, 4)
            .padding(.bottom, 2)
            if typeSize.isAccessibilitySize, !isTight {
                conversationTitle.padding(.horizontal, Space.side)
            }
            if !facts.isEmpty, !isTight {
                FactLine(facts: facts) { navigator.open(.page($0, of: chat)) }
                    .padding(.horizontal, Space.side)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
            if !isTight, let work = chat.work, let notice = ToolsText.outsideReadNotice(for: work, mode: chat.session.agentMode) {
                OutsideReadBanner(
                    notice: notice,
                    showsExternalNote: !chat.session.worker.isLocal,
                    isResetting: isResettingCare,
                    error: resetCareError,
                    onReset: { Task { await resetCare() } }
                )
                .overlay(alignment: .top) { Rule() }
            }
            if !isTight {
                AskedView(socket: chat.socket, isWorking: chat.isWorking, onFinish: { message in
                    chat.draft = chat.draft.isEmpty ? message : chat.draft + "\n\n" + message
                }, onOpen: { point in
                    navigator.open(.chatFile(chat, path: point.path, line: point.line, word: nil))
                })
                .padding(.horizontal, Space.side)
            }
            if let plan = shownPlan {
                PlanStrip(progress: plan, isSlim: true, onSplit: canSplitPlan ? splitPlan : nil,
                          repeatsQuestion: plan.repeats(chat.need?.question?.question), isOpen: showsPlan)
                    .id(showsPlan)
                    .padding(.horizontal, Space.side)
            }
        }
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        // The segments of a plan are an edge already.
        .overlay(alignment: .bottom) { if shownPlan == nil { Rule() } }
    }

    /// The plan while there is something to follow in it, or when somebody asked for it.
    private var shownPlan: PlanProgress? {
        guard !isTight, let plan = chat.plan, showsPlan || !plan.isDone else { return nil }
        if plan.steps.isEmpty, plan.repeats(chat.need?.question?.question) { return nil }
        return plan
    }

    private func splitPlan() {
        navigator.openWorkersSheet(.splitPlan(
            sessionID: chat.session.id,
            project: chat.session.copyOf ?? chat.session.workspacePath,
            isGitRepo: true
        ))
    }

    private var sessionMenu: some View {
        MoreMenu(label: Copy.Places.sessionActionsLabel) {
            Toggle(isOn: $quietSteps) { MenuLine(title: Copy.Screen.quietSteps, icon: .eye) }
            Button(Copy.Screen.retitle, sign: .refresh) {
                let session = chat.session
                Task {
                    do {
                        let next = try await chat.client.askSide(sessionID: session.id, question: "Title", retitle: true)
                        guard chat.session.title == session.title, appState.apiClient === chat.client else { return }
                        chat.choose(SessionChanges(title: next))
                    } catch { chat.socket.lastError = error.localizedDescription }
                }
            }
            Button(Copy.Screen.sideQuestion, sign: .ask) { chat.sideQuestion = SideQuestion() }
            if chat.plan?.isDone == true {
                Button(Copy.Screen.labelPlan, sign: .tasks) { showsPlan.toggle() }
            }
            if offersGoal {
                Button(Copy.Agreed.goal, sign: .plan) {
                    chat.voice.cancelAll()
                    editsGoal = true
                }
                .disabled(!chat.isInReach)
            }
            if offersPreview || chat.work?.proof?.hasProof == true {
                Button(Copy.Preview.title, sign: .preview) { navigator.open(.chatPreview(chat)) }
            }
            if appState.terminalSupport.showsEntry {
                Button(Copy.Terminal.title, sign: .terminal) {
                    navigator.openTerminal(for: chat)
                }
            }
            if showsShareAction {
                Button(Copy.Places.share, sign: .share) { showsShareSheet = true }
            }
            if showsMoveAction {
                Button(Copy.Places.moveToPlace, sign: .mac) { showsMoveSheet = true }
            }
            if showsForkAction {
                Button(Copy.Places.forkHere, sign: .branch) { Task { await forkSessionHere() } }
            }
        }
        .atEdge(.trailing)
        .sheet(isPresented: $editsGoal) {
            if let value = chat.agreed.agreed {
                AgreedEditSheet(agreed: chat.agreed, initial: value, isInReach: chat.isInReach)
            }
        }
    }

    private var agentName: String {
        let worker = chat.session.worker
        if worker.isOnThisMac && worker.isLocal {
            return appState.name(worker)
        }
        let place = worker.isOnThisMac ? nil : appState.places.first(where: { $0.id == worker.placeID })
        return PlacesScreenState.remoteAgentName(
            worker: worker,
            agents: appState.agents,
            place: place,
            placeName: chat.session.placeName
        )
    }

    private var workersContextStrip: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let race = chat.work?.race {
                let badge = Copy.Workers.raceBadge(recommended: race.recommended, kept: race.kept)
                Button {
                    navigator.openWorkersSheet(.race(id: race.id, sessionID: chat.session.id))
                } label: {
                    HStack(spacing: 10) {
                        Text(Copy.Workers.raceHeading)
                            .type(.label)
                            .foregroundStyle(HG.ink)
                        if let badge {
                            Text(badge)
                                .type(.label)
                                .foregroundStyle(race.kept ? HG.accentText : HG.muted)
                        }
                        Spacer(minLength: 8)
                        Chevron().foregroundStyle(HG.dim)
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.row)
            }
            if let group = chat.work?.group {
                let partText = Copy.Workers.partProgress(group.part, of: group.of)
                let noteParts = [partText, group.waitsFor.map(Copy.Workers.groupWaitsFor)]
                    .compactMap { $0 }
                    .filter { !$0.isEmpty }
                Button {
                    navigator.openWorkersSheet(.group(id: group.id, sessionID: chat.session.id))
                } label: {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(group.title.isEmpty ? Copy.Workers.splitPlanHeading : group.title)
                                .type(.label)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.tail)
                            if !noteParts.isEmpty {
                                Text(noteParts.joined(separator: ", "))
                                    .type(.label)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                            }
                        }
                        Spacer(minLength: 8)
                        Chevron().foregroundStyle(HG.dim)
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .overlay(alignment: .top) { if chat.work?.race != nil { Rule() } }
            }
        }
        .padding(.horizontal, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }

    private func place(_ worker: String) -> String {
        if chat.session.hasNoProject { return MultiRepoHeaderText.alone(workerName: worker, fast: chat.session.fast) }
        return chat.session.workspaceName + MultiRepoHeaderText.suffix(
            workerName: worker, fast: chat.session.fast, isInCopy: chat.session.isInCopy,
            repoCount: chat.work?.repos?.count ?? 1)
    }

    /// What is not committed in the folder, where the Mac says nothing about the work itself.
    @ViewBuilder
    private var changes: some View {
        if !chat.isBlank {
            IconButton(.folder, Copy.Files.title) { navigator.open(.chatFiles(chat)) }
        }
        if let changes = chat.changes, changes.added + changes.removed > 0 {
            Button { navigator.open(.chatChanges(chat)) } label: {
                ChangeCounts(added: changes.added, removed: changes.removed)
                    .frame(minWidth: 44, minHeight: 44)
            }
            .buttonStyle(.row)
            .accessibilityHint(Copy.Screen.labelShowsWhatChanged)
        } else if chat.changes != nil, chat.work == nil, !chat.isBlank {
            // The only way to push from here with an older helper.
            IconButton(.changes, Copy.Screen.labelChanges) { navigator.open(.chatChanges(chat)) }
        }
    }
}

// MARK: - Setup status strip

private struct SetupStatusStrip: View {
    let strip: SetupStripState
    let isRetrying: Bool
    let isInReach: Bool
    let error: String?
    let onOpenOutput: () -> Void
    let onRetry: () -> Void
    let onDismiss: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            let isFailed = strip.status?.state == .failed
            let message = Text(verbatim: strip.message)
                .type(Sized.note)
                .foregroundStyle(isFailed ? HG.bad : HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            let buttons = Flow(spacing: 12, lineSpacing: 0) {
                if strip.canOpenOutput {
                    Button(Copy.Setup.openOutput, action: onOpenOutput)
                        .plainButton()
                        .fixedSize()
                }
                if strip.canRetry {
                    Button(Copy.Setup.retry, action: onRetry)
                        .plainButton(HG.accentText)
                        .disabled(!isInReach || isRetrying)
                        .fixedSize()
                }
                IconButton(.close, Copy.Setup.dismiss, size: Sized.iconSmall, action: onDismiss).atEdge(.trailing, of: Sized.iconSmall)
            }

            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    message
                    buttons
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    message
                    buttons
                }
            }
            if let error, !error.isEmpty {
                ProblemText(error)
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 8)
        .frame(maxWidth: ScreenWidth.column, alignment: .leading)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

// MARK: - Agreed goal strip

/// Pinned single-line summary of the agreed goal, decisions, boundaries, and chosen checks.
/// Shared by step 3 and handover flows so both use one store and view.
struct AgreedStrip: View {
    @ObservedObject var agreed: AgreedWork
    let isInReach: Bool
    let onEdit: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isExpanded = false
    @State private var isEditing = false

    var body: some View {
        if let value = agreed.agreed {
            VStack(alignment: .leading, spacing: 0) {
                collapsedRow(value)
                if isExpanded {
                    expandedDetails(value)
                }
            }
            .frame(maxWidth: ScreenWidth.column)
            .frame(maxWidth: .infinity)
            .overlay(alignment: .bottom) { Rule() }
            .sheet(isPresented: $isEditing) {
                AgreedEditSheet(agreed: agreed, initial: value, isInReach: isInReach)
            }
        }
    }

    private func collapsedRow(_ value: Agreed) -> some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        return layout {
            Button { isExpanded.toggle() } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(Copy.Agreed.label)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                    Text(summary(for: value))
                        .type(Sized.note)
                        .foregroundStyle(value.isEmpty ? HG.dim : HG.muted)
                        .lineLimit(typeSize.isAccessibilitySize ? 3 : 1)
                        .truncationMode(.tail)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityHint(Copy.Agreed.opensDetails)

            IconButton(.edit, Copy.Agreed.edit, size: Sized.iconSmall) {
                onEdit()
                isEditing = true
            }
            .disabled(!isInReach)
            .atEdge(.trailing, of: Sized.iconSmall)
        }
        .padding(.horizontal, Space.side)
    }

    private func summary(for value: Agreed) -> String {
        var parts: [String] = []
        let goal = value.goal.trimmingCharacters(in: .whitespacesAndNewlines)
        if !goal.isEmpty { parts.append(goal) }
        if !value.decisions.isEmpty { parts.append(Copy.Agreed.decisionsCount(value.decisions.count)) }
        if !value.boundaries.isEmpty { parts.append(Copy.Agreed.boundariesCount(value.boundaries.count)) }
        if !value.checks.isEmpty { parts.append(value.checks.joined(separator: ", ")) }
        return parts.isEmpty ? Copy.Agreed.empty : parts.joined(separator: ", ")
    }

    private func expandedDetails(_ value: Agreed) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let problem = agreed.problem { WorkProblem(text: problem) }
            if !value.goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                detailSection(Copy.Agreed.goal, lines: [value.goal])
            }
            if !value.decisions.isEmpty {
                detailSection(Copy.Agreed.decisions, lines: value.decisions)
            }
            if !value.boundaries.isEmpty {
                detailSection(Copy.Agreed.boundaries, lines: value.boundaries)
            }
            if !value.checks.isEmpty {
                detailSection(Copy.Agreed.checks, lines: value.checks)
            }
            if !value.failedTries.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(Copy.Agreed.failed).type(Sized.note).foregroundStyle(HG.muted)
                    ForEach(value.failedTries) { entry in
                        failedRow(entry)
                    }
                }
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.bottom, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func detailSection(_ title: String, lines: [String]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).type(Sized.note).foregroundStyle(HG.muted)
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                Text(verbatim: line)
                    .type(Sized.row)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func failedRow(_ entry: FailedTry) -> some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
        return layout {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: entry.summary.isEmpty ? entry.reason : entry.summary)
                    .type(Sized.note)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                if !entry.summary.isEmpty, !entry.reason.isEmpty {
                    Text(verbatim: entry.reason)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !entry.files.isEmpty {
                    Text(verbatim: entry.files.joined(separator: ", "))
                        .type(.monoSmall)
                        .foregroundStyle(HG.dim)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            IconButton(.close, Copy.Agreed.dismiss, size: Sized.iconSmall) {
                Task { await agreed.clearFailedTry(id: entry.id) }
            }
            .disabled(!isInReach || agreed.isSaving)
            .atEdge(.trailing, of: Sized.iconSmall)
        }
        .padding(.top, 6)
        .overlay(alignment: .top) { Rule() }
    }
}

private struct AgreedEditSheet: View {
    @ObservedObject var agreed: AgreedWork
    let isInReach: Bool

    @Environment(\.dismiss) private var dismiss
    @State private var goal: String
    @State private var decisionsText: String
    @State private var boundariesText: String
    @State private var checksText: String
    @State private var draftRevision: Int
    @State private var baselineChecks: [String]

    init(agreed: AgreedWork, initial: Agreed, isInReach: Bool) {
        self.agreed = agreed
        self.isInReach = isInReach
        _goal = State(initialValue: initial.goal)
        _decisionsText = State(initialValue: initial.decisions.joined(separator: "\n"))
        _boundariesText = State(initialValue: initial.boundaries.joined(separator: "\n"))
        _checksText = State(initialValue: initial.checks.joined(separator: "\n"))
        _draftRevision = State(initialValue: initial.revision)
        _baselineChecks = State(initialValue: initial.checks)
    }

    var body: some View {
        BottomSheet(title: Copy.Agreed.label) {
            VStack(alignment: .leading, spacing: 14) {
                editorField(Copy.Agreed.goal, prompt: Copy.Agreed.goalPlaceholder, text: $goal, lines: 1...3)
                editorField(Copy.Agreed.decisions, prompt: Copy.Agreed.decisionsPlaceholder, text: $decisionsText, lines: 2...4)
                editorField(Copy.Agreed.boundaries, prompt: Copy.Agreed.boundariesPlaceholder, text: $boundariesText, lines: 2...4)
                editorField(Copy.Agreed.checks, prompt: Copy.Agreed.checksPlaceholder, text: $checksText, lines: 1...3)
                if let problem = agreed.problem {
                    WorkProblem(text: problem)
                }
                if let latest = agreed.agreed, latest.revision != draftRevision {
                    Button(Copy.Agreed.loadLatest) {
                        goal = latest.goal
                        decisionsText = latest.decisions.joined(separator: "\n")
                        boundariesText = latest.boundaries.joined(separator: "\n")
                        checksText = latest.checks.joined(separator: "\n")
                        draftRevision = latest.revision
                        baselineChecks = latest.checks
                        agreed.problem = nil
                    }
                    .plainButton(HG.accentText)
                }
            }
            .padding(.top, 12)

            VStack(spacing: 12) {
                Button(agreed.isSaving ? Copy.Agreed.saving : Copy.Agreed.save) {
                    save()
                }
                .buttonStyle(.pill(.filled))
                .disabled(!isInReach || agreed.isSaving)

                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(agreed.isSaving)
            }
            .padding(.top, 20)
        }
    }

    private func editorField(_ title: String, prompt: String, text: Binding<String>, lines: ClosedRange<Int>) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(title)
            TextField(prompt, text: text, axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(lines)
                .type(Sized.row)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .codeSurface()
                .disabled(agreed.isSaving)
                .accessibilityLabel(title)
        }
    }

    private func save() {
        let parsedChecks = Self.lines(from: checksText)
        let update = AgreedUpdate(
            goal: goal.trimmingCharacters(in: .whitespacesAndNewlines),
            decisions: Self.lines(from: decisionsText),
            boundaries: Self.lines(from: boundariesText),
            checks: parsedChecks == baselineChecks ? nil : parsedChecks,
            revision: draftRevision
        )
        Task {
            if await agreed.save(update) {
                dismiss()
            }
        }
    }

    private static func lines(from text: String) -> [String] {
        text.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }
}

// MARK: - Pending comments and quick question answers

private struct PendingCommentsStrip: View {
    let count: Int
    let onOpen: () -> Void

    var body: some View {
        if count > 0 {
            Button(action: onOpen) {
                HStack(spacing: 10) {
                    Text(Copy.Changes.commentCount(count))
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Chevron().foregroundStyle(HG.dim)
                }
                .padding(.horizontal, Space.side)
                .frame(minHeight: 44)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
                .background(HG.background)
            }
            .buttonStyle(.row)
            .accessibilityHint(Copy.Changes.pendingCommentsHint)
        }
    }
}

private struct QuickAnswerStrip: View {
    @ObservedObject var chat: ChatModel

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var armed: String?

    var body: some View {
        let row = chat.row
        let raw = QuickQuestionAnswers.options(from: chat.need?.question, work: chat.work)
        let options = row.map { QuickQuestionAnswers.shown(for: $0, options: raw, hasHandler: true) } ?? []
        let key = ([chat.need?.id ?? ""] + options).joined(separator: " ")

        Group {
            if !options.isEmpty {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                    : AnyLayout(Flow(spacing: 8, lineSpacing: 8))
                layout {
                    ForEach(options, id: \.self) { option in
                        Button(option) {
                            guard armed == key else { return }
                            chat.answerQuick(option)
                        }
                        .mainButton(isFilled: false, size: .small)
                        .disabled(!chat.isInReach || chat.running != nil)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 8)
                .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
                .background(HG.background)
            }
        }
        .task(id: key) {
            armed = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armed = key }
        }
    }
}

private struct OutsideReadBanner: View {
    let notice: String
    let showsExternalNote: Bool
    let isResetting: Bool
    let error: String?
    let onReset: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    words
                    resetButton
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    words.frame(maxWidth: .infinity, alignment: .leading)
                    resetButton.fixedSize()
                }
            }
            if let error, !error.isEmpty {
                ProblemText(error)
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 8)
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(notice)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            if showsExternalNote {
                Text(Copy.Tools.outsideReadExternalNote)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var resetButton: some View {
        Button(Copy.Tools.resetCare, action: onReset)
            .buttonStyle(.quiet(HG.accentText, .label, alignment: typeSize.isAccessibilitySize ? .leading : .trailing))
            .disabled(isResetting)
    }
}

// MARK: - The conversation

private struct Conversation: View {
    @ObservedObject var chat: ChatModel
    /// Puts the cursor into the box.
    let write: () -> Void
    let onResetCare: () -> Void

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var end = PageEnd()
    @State private var readingID: String?
    @State private var window = TranscriptWindow()
    @State private var expandedActivityIDs: Set<String> = []
    @State private var quoting: ChatMessage?
    @State private var restoring: ChatMessage?
    @State private var made = MadeFiles()
    @State private var shareProblem: String?

    private struct JumpKey: Equatable {
        let messageID: String?
        let nonce: UInt64
        let itemCount: Int
        let hasHistory: Bool
        let isAttached: Bool
        let completedRefreshKey: String?
    }

    private var isEmpty: Bool {
        chat.items.isEmpty && chat.need?.approval == nil && chat.socket.queuedSteers.isEmpty
            && chat.socket.forks?.isEmpty != false && chat.socket.waiting.isEmpty && chat.socket.firstWords == nil
    }

    private var mayBranch: Bool {
        appState.deviceRights == .all && chat.session.isWritableHere
    }

    /// The files of a conversation without a project, below its last answer.
    private var whatWasMade: some View {
        let service = PhoneFiles.of(chat.client).service
        return VStack(alignment: .leading, spacing: 8) {
            MadeFilesList(made: made, hold: { _ in EmptyModifier() }) { file in
                navigator.open(file.isFolder ? .chatFiles(chat) : .chatFile(chat, path: file.path))
            } showAll: {
                navigator.open(.chatFiles(chat))
            } head: {
                EmptyView()
            } action: { file in
                if !file.isFolder {
                    ShareFileButton(file: FileKey(place: .session(chat.session.id), path: file.path), size: file.size, service: service, problem: $shareProblem)
                }
            }
            if let shareProblem { ProblemText(shareProblem) }
        }
    }

    private func openFork(_ id: String, _ point: String?) {
        navigator.openSession(id: id, messageID: point, in: appState, tipJar: tipJar)
    }

    private func branchMenu(_ message: ChatMessage) -> some View {
        BranchMenu(socket: chat.socket, messageID: message.id, allowed: mayBranch, open: openFork)
    }

    private var appHost: MCPAppHost {
        let chat = chat
        return .conversation(client: chat.client, sessionID: chat.session.id, mode: chat.session.agentMode, draft: { chat.draft }, setDraft: { chat.draft = $0 })
    }

    var body: some View {
        if isEmpty {
            if chat.isBlank {
                BlankConversation(chat: chat, write: write)
            } else if chat.socket.hasHistory {
                // The first words are on their way to the screen.
                Color.clear
            } else {
                Opening(isInReach: chat.isInReach)
            }
        } else {
            let items = chat.items
            let links = ForkLinks.positions(chat.socket.forks, in: items)
            let hidden = window.hidden(of: items.count)
            let jumpKey = JumpKey(
                messageID: chat.targetMessageID,
                nonce: chat.targetMessageNonce,
                itemCount: items.count,
                hasHistory: chat.socket.hasHistory,
                isAttached: chat.socket.connectionState != .disconnected,
                completedRefreshKey: chat.completedTargetRefreshKey
            )
            let lastAnswer = VoiceComposerPolicy.lastReadableMessage(in: chat.socket.messages)?.id
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        ForkLinks(links: links[""], open: openFork)
                        if hidden > 0 {
                            EarlierMessages(count: hidden) { showEarlier() }
                        }
                        ForEach(items.dropFirst(hidden)) { item in
                            view(for: item, lastAnswer: lastAnswer)
                                .id(item.id)
                            ForkLinks(links: links[item.id], open: openFork)
                        }
                        if let first = chat.socket.saidFirst { SentMessage(message: first) }
                        if !made.shown.isEmpty, !chat.isWorking { whatWasMade }
                        WaitingMessages(socket: chat.socket)
                        ending
                    }
                    .scrollTargetLayout(isEnabled: !end.isAtEnd)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 18)
                    .padding(.bottom, 17)
                    .frame(maxWidth: ScreenWidth.column)
                    .frame(maxWidth: .infinity)
                    .standsAt(end)
                }
                .scrollPosition(id: $readingID, anchor: .top)
                .keeps(end)
                .environment(\.pictureFolder, chat.session.workspacePath)
                .environment(\.inlineImageLoader, WorkspaceImages.loader(PhoneFiles.of(chat.client).service, sessionID: chat.session.id))
                .environment(\.mcpAppHost, appHost)
                .environment(\.putBackStep) { [socket = chat.socket] id in Task { await socket.putBack(id) } }
                .environment(\.openAskedSession) { [navigator, appState, tipJar] id in
                    navigator.openSession(id: id, in: appState, tipJar: tipJar)
                }
                .scrollDismissesKeyboard(.interactively)
                .pullForNews { await chat.socket.refreshNow() }
                .background {
                    HoleBehind(
                        begins: chat.socket.firstWords != nil,
                        isRead: chat.need != nil || HoleBehind.isRead(items, said: chat.socket.saidFirst)
                    )
                }
                .overlay(alignment: .bottomTrailing) {
                    if !end.isAtEnd {
                        RoundButton(.toEnd, Copy.Screen.labelGoToEnd, isFilled: false) { end.go(animated: !reduceMotion) }
                            .padding(.trailing, Space.side - 4)
                            .padding(.bottom, 8)
                    }
                }
                .onChange(of: items.count, initial: true) { _, count in window.changed(count: count, isAtEnd: end.isAtEnd) }
                .onChange(of: chat.sentCount) { _, _ in end.go(animated: false) }
                .onChange(of: chat.endRequests) { _, _ in end.go(animated: !reduceMotion) }
                .onChange(of: end.isAtEnd, initial: true) { _, isAtEnd in chat.isAtEnd = isAtEnd }
                .task(id: jumpKey) {
                    await jumpToTargetMessage(in: items, proxy: proxy)
                }
                .modifier(LooksForMadeFiles(
                    session: chat.session, service: PhoneFiles.of(chat.client).service, messages: chat.socket.messages.count,
                    isWorking: chat.isWorking, made: $made
                ))
                .sheet(item: $quoting) { message in
                    QuoteSheet(message: message) { quote in
                        guard message.sessionID == chat.session.id else { return }
                        chat.draft = quote.appending(to: chat.draft)
                    }
                }
                .sheet(item: $restoring) { RestoreSheet(chat: chat, message: $0) }
            }
        }
    }

    private func jumpToTargetMessage(in items: [TranscriptItem], proxy: ScrollViewProxy) async {
        guard let targetID = chat.targetMessageID else { return }
        let nonce = chat.targetMessageNonce
        let refreshKey = "\(nonce):\(targetID)"
        guard let index = ChatModel.transcriptItemIndex(for: targetID, in: items, messages: chat.socket.messages) else {
            let action = ChatModel.missingTargetAction(
                connectionState: chat.socket.connectionState,
                needsManualRetry: chat.socket.needsManualRetry,
                isLoadingHistory: chat.socket.isLoadingHistory,
                hasHistory: chat.socket.hasHistory,
                hasAttemptedRefresh: chat.completedTargetRefreshKey == refreshKey,
                hasConnectionError: chat.socket.connectionError != nil
            )
            switch action {
            case .wait:
                return
            case .clear:
                chat.clearTargetMessage(ifMatching: targetID, nonce: nonce)
                return
            case .refresh:
                chat.refreshForTargetMessage(targetID: targetID, nonce: nonce)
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
        let targetItemID: String
        if case let .activity(activity) = items[index] {
            expandedActivityIDs.insert(activity.id)
            targetItemID = activity.stepID(for: targetID) ?? activity.id
        } else {
            targetItemID = items[index].id
        }
        let pauses = ChatModel.shouldPauseFollowing(forTargetIndex: index, itemCount: items.count)
        if pauses {
            end.pauseFollowing()
        }
        window.reveal(index: index, of: items.count)
        // Wait for newly revealed earlier items to lay out before scrolling to the target.
        await Task.yield()
        try? await Task.sleep(for: .milliseconds(40))
        guard !Task.isCancelled,
              chat.targetMessageID == targetID,
              chat.targetMessageNonce == nonce else {
            return
        }
        proxy.scrollTo(targetItemID, anchor: pauses ? .center : .bottom)
        chat.clearTargetMessage(ifMatching: targetID, nonce: nonce)
    }

    private func showEarlier() {
        end.keepPlace()
        window.showEarlier(of: chat.items.count)
    }

    @ViewBuilder
    private func view(for item: TranscriptItem, lastAnswer: String?) -> some View {
        switch item {
        case let .message(message):
            if message.role == .assistant {
                VStack(alignment: .leading, spacing: 2) {
                    if let worker = message.worker { Text(verbatim: worker.title).type(Sized.note).foregroundStyle(HG.accentText) }
                    MessageText(text: message.content).equatable()
                    if lastAnswer == message.id {
                        HStack(spacing: 0) {
                            CopyButton(label: Copy.Screen.labelCopyAnswer) { UIPasteboard.general.string = message.content }
                            ReadAloudControl(target: .answer(sessionID: chat.session.id)) { chat.readLastAnswer() }
                                .disabled(chat.voice.isBusy)
                        }
                        .atEdge(.leading)
                    }
                }
                .contextMenu {
                    Button(Copy.Screen.quote, sign: .quote) { quoting = message }
                    if lastAnswer != message.id {
                        Button(Copy.Speaking.readAloud, sign: .speak) { chat.readAnswer(message.content) }
                        Button(Copy.Screen.labelCopy, sign: .copy) { UIPasteboard.general.string = message.content }
                    }
                    branchMenu(message)
                }
            } else if message.wasAsked?.isHandOver == true {
                HandOverMessageRow(
                    message: message,
                    handover: chat.work?.handover,
                    isLatestHandOver: message.id == HandOverTranscriptLine.latestHandOverMessageID(in: chat.socket.messages),
                    agents: appState.agents
                )
                .contextMenu { branchMenu(message) }
            } else {
                QuoteLinks(text: message.content, socket: chat.socket) { chat.jump(to: $0) }
                SentMessage(
                    message: message,
                    note: message.role == .steer ? Copy.Screen.labelSentWhileWorking("\(TimestampFormatter.short(message.createdAt))") : nil
                )
                .contextMenu {
                    Button(Copy.Screen.labelCopy, sign: .copy) { UIPasteboard.general.string = message.content }
                    Button(Copy.Screen.labelRestoreFilesToBeforeThis, sign: .undo) {
                        chat.voice.cancelAll()
                        restoring = message
                    }
                    branchMenu(message)
                }
            }
        case let .activity(activity):
            StepList(
                steps: activity.steps, seconds: chat.stepSeconds,
                visibleCount: expandedActivityIDs.contains(activity.id) ? activity.steps.count : 7
            )
            .contextMenu { ActivityBranches(socket: chat.socket, activity: activity, allowed: mayBranch, open: openFork) }
            let did = chat.socket.computer.steps(of: activity.steps.flatMap { $0.tools.map(\.id) })
            if !did.isEmpty {
                ComputerStepsList(steps: did, arrived: chat.socket.computer.arrived) { await chat.socket.computerPicture($0) }
            }
        }
    }

    /// What it wants to do and may not yet, and what waits its turn. The answers stand in the
    /// row above the message field.
    @ViewBuilder
    private var ending: some View {
        if let approval = chat.need?.approval {
            VStack(alignment: .leading, spacing: 8) {
                if let work = chat.work, let firstSource = work.outsideRead.first {
                    let line = ToolsText.taintedApprovalLine(
                        source: firstSource,
                        action: ApprovalText(approval).line.withoutMarks
                    )
                    VStack(alignment: .leading, spacing: 2) {
                        Text(line)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                        Button(Copy.Tools.resetCare, action: onResetCare)
                            .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
                }
                if let question = ComputerQuestion(approval) {
                    if question.fitsInConversation {
                        ComputerCard(question: question) { await chat.socket.computerPicture($0) }
                        ComputerChoices(question: question, isSending: chat.socket.submittingApprovalIDs.contains(approval.id)) { decision in
                            Task { await chat.decide(approval, decision) }
                        }
                        .id(approval.id + approval.argumentsJSON)
                        .padding(.top, 6)
                    } else {
                        // The row above the message box leads to all of it.
                        VStack(alignment: .leading, spacing: 6) {
                            Text(verbatim: question.title).type(.body).foregroundStyle(HG.ink)
                            if !question.text.isEmpty { Text(verbatim: question.text).type(.small).foregroundStyle(HG.muted) }
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                } else {
                    ApprovalBox(
                        approval: approval, folder: chat.session.workspacePath,
                        isInSight: Binding(get: { chat.boxInSight == approval.id }, set: { chat.box(of: approval.id, isInSight: $0) })
                    ) { navigator.open(.chatApproval(chat, approvalID: approval.id)) }
                }
            }
        }
        ForEach(Array(chat.socket.queuedSteers.enumerated()), id: \.element.id) { index, queued in
            if let worker = queued.worker { Text(verbatim: worker.chip).type(Sized.note) }
            let place = queued.paused ? Copy.Screen.labelPausedMessage
                    : index == 0 ? Copy.Screen.labelNextInQueue : Copy.Screen.labelNumberInQueue("\(index + 1)")
            QueuedMessage(
                text: queued.content,
                pictureCount: queued.imageDataURLs.count,
                attachments: queued.attachments,
                audio: queued.audioClips,
                place: place,
                position: QueuePosition(socket: chat.socket, item: queued, place: place),
                isBusy: chat.socket.cancellingSteerIDs.contains(queued.id),
                canChange: queued.canChange && queued.mode == .queue,
                onChange: { original, content in
                    await chat.socket.changeSteer(queued, original: original, content: content)
                },
                onRecover: { chat.draft = QueueEdit.keeping($0, in: chat.draft) },
                // Taking it back keeps the words: they return to the box if it is free.
                onRemove: { Task {
                    if await chat.socket.cancelSteer(steerID: queued.id), chat.draft.isEmpty { chat.draft = await chat.socket.again(queued) }
                } }
            )
        }
    }

}

/// Until the Mac has sent what was said so far.
private struct Opening: View {
    let isInReach: Bool

    var body: some View {
        VStack(spacing: 18) {
            if isInReach { OrbitRing(size: 44, dotSize: 12, lineWidth: 2) } else { QuietHole(size: 84) }
            Text(isInReach ? Copy.Screen.labelOpeningSession : Copy.Screen.labelWaitingForYourMacToRespond)
                .type(.small)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.updatesFrequently)
    }
}

/// A session in which nothing has been said yet, such as one that was begun in the terminal.
private struct BlankConversation: View {
    @ObservedObject var chat: ChatModel
    /// Puts the cursor into the box.
    let write: () -> Void
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var starters: [FolderStarter] = []

    var body: some View {
        GeometryReader { proxy in
            ScrollView {
                VStack(spacing: 0) {
                    Spacer(minLength: 12)
                    let size = min(230, max(120, proxy.size.height * 0.4))
                    BlackHoleView(
                        state: .idle, size: size, framing: .open, touch: .turnAndRipple, hasSky: true,
                        isCovered: navigator.path.last != .chat(chat)
                    )
                    .leavesFromHere()
                    Text(Copy.FirstStart.prompt)
                        .type(.title)
                        .foregroundStyle(HG.ink)
                        .padding(.top, 14)
                        .accessibilityAddTraits(.isHeader)
                    Text(chat.session.agentMode.explanation(asksForFiles: !chat.session.autoApprove))
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 8)
                        .padding(.bottom, 20)
                    if !chat.session.isImportedPhone {
                        StartPoints(points: StartPage.points(for: chat.session, starters: starters), text: PastedDraft(chat.draft).prompt) { point in
                            guard case let .write(words) = point.does else { return }
                            chat.draft = PastedDraft(chat.draft).saying(words)
                            write()
                        }
                        .disabled(chat.voice.isBusy)
                    }
                    Spacer(minLength: 12)
                }
                .padding(.horizontal, Space.side)
                .frame(minHeight: proxy.size.height)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
            .scrollDismissesKeyboard(.interactively)
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: starters)
        .task {
            guard !chat.session.hasNoProject, !chat.session.isImportedPhone, let client = appState.apiClient else { return }
            let folder = chat.session.workspacePath
            starters = StartPage.starters(
                (try? await client.loadFolderStarters(for: folder))?.response ?? FirstStartState.fallbackStarters(for: folder)
            )
        }
    }
}

// MARK: - How far it may go

/// How freely it works, for an open session.
struct ReachSheet: View {
    @EnvironmentObject private var appState: AppState
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Screen.labelModeAndAccess) {
            let session = chat.session
            ReachPicker(mode: session.agentMode, bypassModes: appState.offersBypass && session.isWritableHere,
                        asksForFiles: !session.autoApprove) { mode in
                guard mode != session.agentMode else { return }
                chat.choose(SessionChanges(mode: mode))
            }
            .padding(.top, 20)
            FreelyChoices(
                mode: session.agentMode,
                agent: session.worker.modeAgent(in: appState.agents),
                approvesFiles: Binding(get: { session.autoApprove }, set: { chat.choose(SessionChanges(approvesEverything: $0)) }),
                sandbox: Binding(get: { session.sandboxPolicy }, set: { chat.choose(SessionChanges(sandbox: $0)) })
            )
            .padding(.top, 16)
            VStack(spacing: 0) {
                if ComputerSwitch(about: chat.socket.computer.about, state: chat.socket.computer.state) != .hidden {
                    Button {
                        dismiss()
                        navigator.open(.otherApps(chat))
                    } label: {
                        LinkRowLabel(
                            title: Copy.Computer.switchName,
                            note: chat.socket.computer.state?.isOn == true ? Copy.Computer.switchOn : Copy.Computer.switchOff
                        )
                    }
                    .buttonStyle(.row)
                }
                if session.withoutProject {
                    Button {
                        chat.makeProject()
                        dismiss()
                    } label: {
                        LinkRowLabel(title: Copy.Made.makeProject, note: Copy.Made.makeProjectNote, hasArrow: false)
                    }
                    .buttonStyle(.row)
                }
                // A copy belongs to its session, so that one stays where it is.
                if session.copyOf == nil {
                    Button {
                        dismiss()
                        navigator.open(.chatFolder(chat))
                    } label: {
                        LinkRowLabel(title: Copy.Screen.labelFolder, note: PathWords.short(session.workspacePath))
                    }
                    .buttonStyle(.row)
                }
            }
            .padding(.top, 14)
            Button(Copy.Screen.labelDone) { dismiss() }
                .buttonStyle(.pill(.outlined))
                .padding(.top, 16)
        }
    }
}

/// Below the stops: whether it asks before it changes a file, and where its commands may write.
/// The same for a new session and an open one.
struct FreelyChoices: View {
    let mode: AgentMode
    let agent: AgentInfo?
    @Binding var approvesFiles: Bool
    @Binding var sandbox: SandboxPolicy

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Toggle(isOn: Binding(get: { !approvesFiles }, set: { approvesFiles = !$0 })) {
                RowText(title: Copy.Freely.asksForFiles, note: mode == .agent ? nil : Copy.Freely.asksForFilesRests)
            }
            .toggleStyle(SwitchStyle())
            .disabled(mode != .agent)
            .padding(.vertical, 8)
            .frame(minHeight: 62)
            .overlay(alignment: .top) { Rule() }
            if let note = mode.reviewNote(for: agent) {
                SheetText(note)
            }
            if mode.showsSandbox(for: agent) {
                SectionLabel(Copy.Screen.labelWhereCommandsCanWrite)
                    .padding(.top, 18)
                    .padding(.bottom, 8)
                    .overlay(alignment: .top) { Rule() }
                ForEach(SandboxPolicy.allCases) { policy in
                    ChoiceRow(title: policy.title, note: policy.note, isOn: sandbox == policy, minHeight: 62, hasRule: policy != SandboxPolicy.allCases.first) {
                        sandbox = policy
                    }
                }
            }
        }
    }
}
