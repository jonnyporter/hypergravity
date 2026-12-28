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
        // The card of work in another app has its own buttons, so no second row asks the same.
        if approval.flatMap(ComputerQuestion.init) != nil { row = nil }
        // It goes on by itself once macOS allows it, so the filled button is the way to that.
        if socket.computer.state?.waitsFor == .permission, case var .step(step)? = row?.next, step.action == .answer {
            step.isQuiet = true
            row?.next = .step(step)
        }
        if app.activeApps.contains(where: { $0.session == session.id }) {
            if row?.next?.action == .stop { row?.next = nil }
            row?.also.removeAll { $0.action == .stop }
        }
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
            words = Copy.Summary.loading(app.modelName(load.modelID), load.percentText)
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

/// What this Mac is ready for, in plain words.
@MainActor
struct MacSentence {
    let title: String
    let note: String
    /// The same without what the title says already, where there is little room.
    let short: String

    init(_ app: AppModel) {
        self.init(app, prefersReadyAgents: false)
    }

    /// Subtitle for the sidebar's `This Mac` row, preferring ready agents over LM Studio notices.
    static func sidebar(_ app: AppModel) -> MacSentence {
        MacSentence(app, prefersReadyAgents: true)
    }

    /// LM Studio status text for local-model views such as `WorkerChoice`.
    static func lmStudioNotice(for modelServer: ModelServer) -> (title: String, note: String)? {
        switch modelServer {
        case .notInstalled:
            return (Copy.Summary.missingStudio, Copy.Summary.needStudio)
        case .closed:
            return (Copy.Summary.closedStudio, Copy.Summary.openStudio)
        case let .farAway(host):
            return (Copy.Summary.noModels, Copy.Summary.notResponding(host))
        case .unknown, .noModels, .noneLoaded, .ready:
            return nil
        }
    }

    private init(_ app: AppModel, prefersReadyAgents: Bool) {
        self.init(
            loading: app.loading,
            loadingName: app.loading.map { app.modelName($0.modelID) },
            supervisorState: app.supervisor.state,
            modelServer: app.modelServer,
            isConnected: app.isConnected,
            memory: app.memory,
            modelPlaces: app.modelPlaces,
            loadedModelName: app.loadedModel?.displayName ?? app.status?.loadedModels.first.map(app.modelName),
            readySummary: app.readySummary,
            prefersReadyAgents: prefersReadyAgents
        )
    }

    init(
        loading: ModelLoading? = nil,
        loadingName: String? = nil,
        supervisorState: HelperSupervisor.State,
        modelServer: ModelServer,
        isConnected: Bool = true,
        memory: MemoryShare? = nil,
        modelPlaces: [ListedPlace] = [],
        loadedModelName: String? = nil,
        readySummary: MacReadySummary,
        prefersReadyAgents: Bool = false
    ) {
        let words = Self.read(
            loading: loading,
            loadingName: loadingName,
            supervisorState: supervisorState,
            modelServer: modelServer,
            isConnected: isConnected,
            memory: memory,
            modelPlaces: modelPlaces,
            loadedModelName: loadedModelName,
            readySummary: readySummary,
            prefersReadyAgents: prefersReadyAgents
        )
        (title, note) = (words.title, words.note)
        short = words.short ?? words.note
    }

    /// Mirrors `HelperNotice` titles without referencing `StartView`, which `HypergravityTests` omits.
    static func helperErrorTitle(_ state: HelperSupervisor.State) -> String? {
        switch state {
        case .starting, .running, .stopped:
            return nil
        case let .restarting(count):
            return count > 1 ? Copy.Summary.stopping : nil
        case .portTaken:
            return Copy.StartPage.connectionTaken
        case .damagedSettings:
            return Copy.Screen.labelCanTReadSettingsFile
        case .failed:
            return Copy.Screen.labelHypergravityDidnTStart
        }
    }

    private static func read(
        loading: ModelLoading?,
        loadingName: String?,
        supervisorState: HelperSupervisor.State,
        modelServer: ModelServer,
        isConnected: Bool,
        memory: MemoryShare?,
        modelPlaces: [ListedPlace],
        loadedModelName: String?,
        readySummary: MacReadySummary,
        prefersReadyAgents: Bool
    ) -> (title: String, note: String, short: String?) {
        let free = memory.map { Copy.Summary.memory(MemoryWords.number($0.free), MemoryWords.gigabytes($0.total)) }
        if let loading {
            let name = loadingName ?? PathWords.name(loading.modelID)
            return (name, Copy.Summary.progress(String(ModelRowWords.percent(loading.progress))), nil)
        }
        if let helperTitle = helperErrorTitle(supervisorState) {
            return (Copy.Summary.stopped, helperTitle + ".", nil)
        }
        switch modelServer {
        case .unknown:
            guard isConnected else { return (Copy.Summary.starting, "", nil) }
            if readySummary.isReady {
                return (readySummary.sidebarSubtitle, free ?? "", nil)
            }
            return (Copy.Summary.checking, "", nil)
        case .notInstalled, .closed, .farAway:
            if prefersReadyAgents, readySummary.readyAgentCount > 0 {
                return (readySummary.sidebarSubtitle, free ?? "", nil)
            }
            if let notice = lmStudioNotice(for: modelServer) {
                return (notice.title, notice.note, nil)
            }
            return (readySummary.sidebarSubtitle, free ?? "", nil)
        case .noModels:
            if readySummary.readyAgentCount == 0,
               let placeLine = modelPlaces.first(where: { $0.state != .there })?.problemLine {
                return (placeLine, free ?? "", nil)
            }
            return (readySummary.sidebarSubtitle, free ?? "", nil)
        case .noneLoaded:
            if readySummary.readyAgentCount == 0,
               readySummary.readyModelCount == 0,
               let placeLine = modelPlaces.first(where: { $0.state != .there })?.problemLine {
                return (placeLine, free ?? "", nil)
            }
            let fallback = (readySummary.readyAgentCount == 0 && readySummary.readyModelCount > 0)
                ? Copy.Summary.loadOnSend
                : ""
            return (readySummary.sidebarSubtitle, free ?? fallback, nil)
        case .ready:
            let name = loadedModelName ?? Copy.Summary.readyModel
            // In a line this short only the fact. The page says how much and why.
            let isOnDisk = memory?.isModelMostlyOnDisk == true
            let loaded = isOnDisk ? Copy.Summary.onDisk : Copy.Summary.loaded
            let note = [loaded, free].compactMap { $0 }.joined(separator: " ")
            return (name, note, isOnDisk ? note : free ?? loaded)
        }
    }
}

/// Decides what `This Mac` shows while `app.agents` is empty without treating transient errors as 404.
enum AgentsEmptyState: Equatable, Sendable {
    case checking
    case unsupported

    var text: String {
        switch self {
        case .checking: return Copy.Agents.checking
        case .unsupported: return Copy.FirstStart.updateMacForAgents
        }
    }

    static func resolve(isOldHelper: Bool, agentsRouteReturned404: Bool) -> AgentsEmptyState {
        (isOldHelper || agentsRouteReturned404) ? .unsupported : .checking
    }

    static func isRouteMissing(_ error: Error) -> Bool {
        (error as? APIError)?.statusCode == 404
    }
}

/// Row data for `ModelFoldersSheet`, preserving exact `PlaceState` values such as `drive_silent`.
struct ModelFolderRow: Identifiable, Equatable, Sendable {
    var id: String { path }
    let path: String
    let name: String
    let displayPath: String
    let countText: String?
    let problemLine: String?
    let offersOpenSetting: Bool
    let canForget: Bool
}

enum ModelFoldersSheetModel {
    static func rows(
        from listedPlaces: [ListedPlace],
        customDestination: String?,
        hasLoadedSettings: Bool
    ) -> [ModelFolderRow] {
        listedPlaces.map { listed in
            let base = ModelSettingsModel.placeRow(
                for: listed.place,
                customDestination: hasLoadedSettings ? customDestination : nil
            )
            let isUnavailable = listed.state != .there
            let countText: String? = isUnavailable
                ? (listed.place.models > 0 ? Copy.Models.folderModelCount(listed.place.models) : nil)
                : base.countText
            let problemLine = isUnavailable ? listed.problemLine : base.problemLine
            let offersOpenSetting = base.offersOpenSetting || listed.state.mayNeedMacPermission
            let canForget = hasLoadedSettings && base.canForget
            return ModelFolderRow(
                path: base.path,
                name: base.name,
                displayPath: base.displayPath,
                countText: countText,
                problemLine: problemLine,
                offersOpenSetting: offersOpenSetting,
                canForget: canForget
            )
        }
    }

    static func hasForgettableRow(_ rows: [ModelFolderRow]) -> Bool {
        rows.contains(where: \.canForget)
    }
}
