import SwiftUI

/// What stands behind a fact about the work of a session: its checks, a clash, or the main
/// branch (with a PR tab when the session has one).
struct WorkScreen: View {
    @ObservedObject var chat: ChatModel
    let place: WorkPlace
    @ObservedObject private var multi: MultiRepoSessionModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @State private var selectedTab: WorkTab = .primary
    @State private var workersSupported = false

    init(chat: ChatModel, place: WorkPlace) {
        self.chat = chat
        self.place = place
        multi = MultiRepoSessionModel.shared(for: chat)
    }

    private enum WorkTab: Hashable {
        case request, primary, race, plan
    }

    private var isOnTop: Bool { navigator.path.last == .chatWork(chat, place) }
    private var activePR: Work.Request? { place == .main ? chat.work?.request : nil }
    private var activeRace: Work.Race? { chat.work?.race }
    private var activeGroup: Work.Group? { chat.work?.group }
    private var planSteps: [PlanStep] {
        chat.socket.planSteps.isEmpty ? chat.session.planSteps : chat.socket.planSteps
    }
    private var canSplitPlan: Bool {
        GroupViewState.canSplitPlan(
            isWorkersSupported: workersSupported,
            hasGroup: activeGroup != nil,
            planStepCount: planSteps.count,
            isGitRepo: chat.changesResponse?.isGitRepo
        )
    }
    private var canStartRace: Bool {
        workersSupported && chat.changesResponse?.isGitRepo == true && activeRace == nil
    }
    private var availableTabs: [WorkTab] {
        var tabs: [WorkTab] = activePR != nil ? [.request, .primary] : [.primary]
        if activeRace != nil { tabs.append(.race) }
        if activeGroup != nil { tabs.append(.plan) }
        return tabs
    }
    private var presentedWorkersSheet: Binding<WorkersSheetTarget?> {
        Binding(
            get: { isOnTop ? navigator.workersSheet : nil },
            set: { next in
                if next == nil { navigator.closeWorkersSheet() }
            }
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: title)
            // A step taken here can be refused, and the session's own line is below this screen.
            if let notice = chat.socket.notice {
                NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
                    .padding(.horizontal, Space.side)
                    .frame(maxWidth: ScreenWidth.column)
            }
            if availableTabs.count > 1 {
                SegmentRow(
                    label: tabTitle(selectedTab),
                    options: availableTabs,
                    selection: $selectedTab
                ) { tab in
                    tabTitle(tab)
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 8)
                .frame(maxWidth: ScreenWidth.column)
            }
            if selectedTab == .primary, canSplitPlan || canStartRace {
                workersActionsBar
            }
            if let approval = chat.need?.approval, approval.isHook, selectedTab == .primary {
                HookApprovalRow(
                    approval: approval,
                    work: chat.work,
                    isSending: chat.running != nil,
                    isInReach: chat.isInReach,
                    onStep: { action in
                        Task { await chat.steps.run(action, work: chat.work, approval: approval) }
                    }
                )
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
                .frame(maxWidth: ScreenWidth.column)
            }
            page
        }
        .screen()
        .environment(\.isMacInReach, chat.isInReach)
        .task(id: "\(appState.pairingGeneration)-\(appState.networkGeneration)-\(scenePhase == .active)-\(chat.session.id)") {
            guard scenePhase == .active else { return }
            let support = await chat.client.probeWorkers()
            if support != .unavailable {
                workersSupported = (support == .supported)
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            workersSupported = false
        }
        .onChange(of: availableTabs) { _, tabs in
            if !tabs.contains(selectedTab) { selectedTab = .primary }
        }
        .sheet(item: presentedWorkersSheet) { target in
            WorkersSheetHost(target: target, chat: chat)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        }

        .task {
            guard chat.work?.isMultiRepo == true else { return }
            switch place {
            case .changes, .checks:
                await multi.loadChecks()
            case .main:
                multi.captureLandingID()
                await multi.loadChanges()
            case .clash:
                break
            }
        }
        .onChange(of: chat.work?.isMultiRepo) { _, isMulti in
            guard isMulti == true else { return }
            Task {
                switch place {
                case .changes, .checks:
                    await multi.loadChecks()
                case .main:
                    multi.captureLandingID()
                    await multi.loadChanges()
                case .clash:
                    break
                }
            }
        }
        .onChange(of: chat.work?.landing?.landingID) { _, _ in
            multi.captureLandingID()
        }
    }

    private var workersActionsBar: some View {
        let project = chat.session.copyOf ?? chat.session.workspacePath
        return HStack(spacing: 16) {
            if canStartRace {
                Button(Copy.Workers.startRace) {
                    navigator.openWorkersSheet(.startRace(
                        project: project,
                        defaultAgentID: chat.session.worker.agentID,
                        isGitRepo: true
                    ))
                }
                .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                .fixedSize()
            }
            if canSplitPlan {
                Button(Copy.Workers.splitPlan) {
                    navigator.openWorkersSheet(.splitPlan(
                        sessionID: chat.session.id,
                        project: project,
                        isGitRepo: true
                    ))
                }
                .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                .fixedSize()
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Space.side)
        .frame(maxWidth: ScreenWidth.column)
    }

    private func tabTitle(_ tab: WorkTab) -> String {
        switch tab {
        case .request:
            return activePR.map { Copy.PullRequest.tab($0.number) } ?? Copy.Screen.labelPr
        case .primary:
            switch place {
            case .changes, .checks: return Copy.Checks.name
            case .clash: return Copy.Clash.name
            case .main: return Copy.Main.name(chat.work?.main?.branch ?? "main")
            }
        case .race:
            return Copy.Workers.raceHeading
        case .plan:
            return Copy.Workers.splitPlanHeading
        }
    }

    private var title: String {
        switch selectedTab {
        case .race: return Copy.Workers.raceHeading
        case .plan: return activeGroup?.title.isEmpty == false ? activeGroup!.title : Copy.Workers.splitPlanHeading
        case .request:
            if let pr = activePR { return Copy.PullRequest.tab(pr.number) }
            return tabTitle(.primary)
        case .primary:
            return tabTitle(.primary)
        }
    }

    @ViewBuilder
    private var page: some View {
        let session = chat.session
        // For a copy, the folder it was made from is the project.
        let path = session.copyOf ?? session.workspacePath
        if selectedTab == .race, let race = activeRace {
            RaceComparisonView(raceID: race.id, isActive: isOnTop) { sessionID in
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        } else if selectedTab == .plan, let group = activeGroup {
            GroupDetailView(groupID: group.id, isActive: isOnTop) { sessionID in
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        } else {
            switch place {
            case .changes, .checks:
                if multi.showsMultiRepoChecks {
                    MultiRepoChecksContent(chat: chat, model: multi, onStep: take)
                } else {
                    ChecksView(
                        checks: chat.checks, work: chat.work, project: session.workspaceName, path: path,
                        running: chat.steps.running, loadProofMedia: chat.client.proofMediaLoader(),
                    onStep: take
                    )
                }
            case .clash:
                if chat.work?.isMultiRepo == true,
                   !multi.isUnsupported,
                   (chat.work?.repos ?? []).contains(where: { $0.isWritableGit && ($0.clash?.state == .lines || $0.clash?.state == .sameFile) }) {
                    MultiRepoClashContent(
                        chat: chat,
                        model: multi,
                        ourName: "\(session.title), \(appState.name(session.worker))",
                        onStep: take
                    )
                } else {
                    ClashView(
                        clash: chat.clash, work: chat.work, ourName: "\(session.title), \(appState.name(session.worker))",
                        running: chat.steps.running, onStep: take
                    )
                }
            case .main:
                if selectedTab == .request, let pr = activePR {
                    RequestScreenContent(
                        chat: chat,
                        fallbackRequest: pr,
                        projectPath: path,
                        showsSocketNotice: false,
                        onOpenFile: { filePath, line in navigator.open(.chatFile(chat, path: filePath, line: line)) },
                        onOpenMessage: { sessionID, messageID in navigator.openSession(id: sessionID, messageID: messageID, in: appState, tipJar: tipJar) },
                        onOpenCommit: { navigator.open(.chatCommit(chat, forRequest: false)) }
                    )
                } else if let work = chat.work {
                    let showsHook = chat.need?.approval?.isHook == true
                    if multi.showsMultiRepoChanges {
                        MultiRepoMainContent(
                            chat: chat,
                            model: multi,
                            work: work,
                            isQuiet: showsHook,
                            onStep: take
                        )
                    } else {
                        MainView(
                            main: chat.main, work: work, sessionID: session.id,
                            onUndo: { chat.socket.take($0); Task { await chat.refreshChanges() } },
                            path: path, isOwnCopy: session.isInCopy, isQuiet: showsHook, running: chat.steps.running,
                            onAsk: { navigator.ask(ChoiceWords.aboutLost(work.main?.branch ?? "main"), in: chat) }, onStep: take
                        )
                    }
                } else {
                    Spacer(minLength: 0)
                }
            }
        }
    }

    private func take(_ step: Work.Step) { navigator.take(step, in: chat) }
}

// MARK: - Git hook approval row (shared by WorkScreen, RequestScreen, and CommitScreen)

/// Displays a pending Git hook approval and routes decisions through `WorkSteps` with `hook_sha256`.
struct HookApprovalRow: View {
    let approval: ApprovalRequest
    let work: Work?
    var isSending = false
    var isInReach = true
    let onStep: (Work.Action) -> Void

    @State private var showsHook = false
    @State private var armedID: String?

    private var isArmed: Bool { armedID == approval.id && !isSending && isInReach }

    private var headline: String {
        let name = approval.hookName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let summary = approval.hookSummary?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !name.isEmpty && !summary.isEmpty {
            return Copy.Hook.runs(name, summary)
        }
        return approval.summary.isEmpty ? Copy.Hook.runs(name.isEmpty ? "git" : name, "") : approval.summary
    }

    private var hookBody: String {
        let command = approval.command?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return command.isEmpty ? approval.readableArguments : command
    }

    var body: some View {
        let offersTrust = approval.hasHookSHA256 && work?.asks?.id == approval.id && work?.offers(.alwaysAllow) != nil
        VStack(alignment: .leading, spacing: 8) {
            Text.marked(headline, code: .monoInline)
                .type(Sized.strong)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
            if !approval.hasHookSHA256 {
                WorkProblem(text: Copy.Hook.missingHash)
            }
            if showsHook {
                CodeLines(text: hookBody)
            }
            Flow(spacing: 14, lineSpacing: 0) {
                Button(Copy.Row.allow) { if isArmed { onStep(.allow) } }
                    .mainButton(isFilled: true, size: .small)
                    .disabled(!approval.hasHookSHA256 || !isInReach || isSending)
                Button(Copy.Row.refuse) { if isArmed { onStep(.refuse) } }
                    .plainButton(HG.bad, isStrong: true)
                    .disabled(!isInReach || isSending)
                if offersTrust {
                    Button(Copy.Hook.trust) { if isArmed { onStep(.alwaysAllow) } }
                        .plainButton(HG.muted, isStrong: true)
                        .disabled(!isInReach || isSending)
                }
                Button(showsHook ? Copy.Hook.hide : Copy.Hook.show) { showsHook.toggle() }
                    .plainButton()
            }
        }
        .padding(.vertical, 12)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
        .task(id: approval.id) {
            armedID = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armedID = approval.id }
        }
    }
}

// MARK: - Project merge queue, rules, PR list, and Issues state (ready for p2-6)

/// Outcome of attempting to start a merge batch from a reviewed snapshot.
enum MergeAllOutcome: Equatable, Sendable {
    case started
    case refused(eligible: [MergeQueue.Eligible])
    case failed
}

/// View-independent state for Step 4 project sections until `ProjectScreen` mounts them.
@MainActor
final class ProjectMergeModel: ObservableObject {
    @Published private(set) var snapshot: ProjectMergeSnapshot?
    @Published private(set) var isLoadingMerge = false
    @Published private(set) var isStartingBatch = false
    @Published private(set) var isCancellingBatch = false
    @Published private(set) var isSavingRules = false
    @Published var mergeProblem: String?
    @Published var rulesProblem: String?

    @Published private(set) var supportsRequests = false
    @Published private(set) var requests: [PullRequestSummary] = []
    @Published private(set) var requestsView: RequestView = .mine
    @Published private(set) var requestsHasMore = false
    @Published private(set) var isLoadingRequests = false
    @Published var requestsProblem: String?
    private var requestsPage = 1
    private var requestsClock = 0

    @Published private(set) var supportsIssues = false
    @Published private(set) var issues: [ProjectIssue] = []
    @Published var issueQuery = ""
    @Published private(set) var loadedIssueQuery = ""
    @Published private(set) var issuesHasMore = false
    @Published private(set) var isLoadingIssues = false
    @Published var issuesProblem: String?
    private var issuesPage = 1
    private var issuesClock = 0

    let path: String
    let client: any MergeQueueHelper & PullRequestHelper

    init(path: String, client: any MergeQueueHelper & PullRequestHelper) {
        self.path = path
        self.client = client
    }

    var targetBranch: String { snapshot?.target ?? "main" }
    var eligible: [MergeQueue.Eligible] { snapshot?.mergeQueue?.eligible ?? [] }
    var queueItems: [MergeQueue.Item] { snapshot?.mergeQueue?.items ?? [] }
    var batchID: String? { snapshot?.mergeQueue?.batchID }

    var hasAnyRules: Bool {
        guard let snapshot else { return false }
        return snapshot.fetchBeforeMerge != nil
            || snapshot.hasAutoTrashSetting
            || snapshot.stripAgentNames != nil
            || snapshot.host != nil
    }

    func loadAll() async {
        await loadMerge()
        async let reqTask: Void = loadRequests(reset: true)
        async let issueTask: Void = loadIssues(reset: true)
        _ = await (reqTask, issueTask)
    }

    func loadMerge() async {
        isLoadingMerge = true
        defer { isLoadingMerge = false }
        do {
            snapshot = try await client.fetchProjectMerge(path: path)
            mergeProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                mergeProblem = nil
                return
            }
            mergeProblem = error.localizedDescription
        }
    }

    /// Submits the exact reviewed `(sessions, target)` snapshot so live refreshes cannot swap items.
    @discardableResult
    func startMergeAll(
        sessions: [MergeQueue.Eligible],
        target: String,
        autoResolve: Bool
    ) async -> MergeAllOutcome {
        guard !isStartingBatch, !sessions.isEmpty else { return .failed }
        isStartingBatch = true
        defer { isStartingBatch = false }
        let request = MergeAllRequest(
            path: path,
            target: target,
            sessions: sessions.map(MergeAllRequest.SessionRef.init),
            autoResolve: autoResolve
        )
        do {
            _ = try await client.startMergeAll(request)
            mergeProblem = nil
            await loadMerge()
            return .started
        } catch let MergeAllError.refused(refusal) {
            var updated = snapshot ?? ProjectMergeSnapshot(path: path, target: target)
            var queue = updated.mergeQueue ?? MergeQueue()
            queue.eligible = refusal.eligible
            updated.mergeQueue = queue
            snapshot = updated
            mergeProblem = Self.formatRefusal(refusal, sessions: sessions)
            return .refused(eligible: refusal.eligible)
        } catch {
            if !error.isCancellation { mergeProblem = error.localizedDescription }
            return .failed
        }
    }

    private static func formatRefusal(_ refusal: MergeAllRefusal, sessions: [MergeQueue.Eligible]) -> String {
        let base = refusal.detail.isEmpty ? Copy.Row.changedMeanwhile : refusal.detail
        guard !refusal.reasons.isEmpty else { return base }
        let titlesByID = Dictionary(sessions.map { ($0.sessionID, $0.title) }, uniquingKeysWith: { first, _ in first })
        let details = refusal.reasons.keys.sorted().compactMap { id -> String? in
            guard let reason = refusal.reasons[id], !reason.isEmpty else { return nil }
            let name = titlesByID[id] ?? id
            return "\(name): \(reason)"
        }
        guard !details.isEmpty else { return base }
        return ([base] + details).joined(separator: "\n")
    }

    func cancelBatch() async {
        guard !isCancellingBatch, let batchID, !batchID.isEmpty else { return }
        isCancellingBatch = true
        defer { isCancellingBatch = false }
        do {
            _ = try await client.cancelMergeAll(path: path, batchID: batchID)
            mergeProblem = nil
            await loadMerge()
        } catch {
            if !error.isCancellation { mergeProblem = error.localizedDescription }
        }
    }

    func setFetchBeforeMerge(_ enabled: Bool) async {
        guard !isSavingRules else { return }
        let previous = snapshot?.fetchBeforeMerge
        snapshot?.fetchBeforeMerge = enabled
        isSavingRules = true
        defer { isSavingRules = false }
        do {
            snapshot = try await client.changeProjectMergeRules(
                ProjectMergeRulesChange(fetchBeforeMerge: enabled),
                path: path
            )
            rulesProblem = nil
        } catch {
            snapshot?.fetchBeforeMerge = previous
            if !error.isCancellation { rulesProblem = error.localizedDescription }
        }
    }

    func selectRequestsView(_ view: RequestView) async {
        guard view != requestsView else { return }
        requestsView = view
        await loadRequests(reset: true)
    }

    func loadRequests(reset: Bool) async {
        requestsClock &+= 1
        let started = requestsClock
        let nextPage = reset ? 1 : requestsPage + 1
        isLoadingRequests = true
        defer { if requestsClock == started { isLoadingRequests = false } }
        do {
            let answer = try await client.fetchProjectRequests(path: path, view: requestsView, page: nextPage)
            guard !Task.isCancelled, requestsClock == started else { return }
            supportsRequests = true
            requests = reset ? answer.requests : requests + answer.requests
            requestsPage = answer.page
            requestsHasMore = answer.hasMore
            requestsProblem = nil
        } catch {
            guard !Task.isCancelled, requestsClock == started, !error.isCancellation else { return }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                supportsRequests = false
                requestsProblem = nil
                return
            }
            supportsRequests = true
            requestsProblem = error.localizedDescription
        }
    }

    func loadIssues(reset: Bool) async {
        // Keep pagination bound to the displayed query during search debounce.
        if !reset && issueQuery != loadedIssueQuery { return }
        let query = reset ? issueQuery : loadedIssueQuery
        issuesClock &+= 1
        let started = issuesClock
        let nextPage = reset ? 1 : issuesPage + 1
        isLoadingIssues = true
        defer { if issuesClock == started { isLoadingIssues = false } }
        do {
            let answer = try await client.fetchProjectIssues(path: path, query: query, state: "open", page: nextPage)
            guard !Task.isCancelled, issuesClock == started else { return }
            supportsIssues = true
            loadedIssueQuery = query
            issues = reset ? answer.issues : issues + answer.issues
            issuesPage = answer.page
            issuesHasMore = answer.hasMore
            issuesProblem = nil
        } catch {
            guard !Task.isCancelled, issuesClock == started, !error.isCancellation else { return }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                supportsIssues = false
                issuesProblem = nil
                return
            }
            supportsIssues = true
            issuesProblem = error.localizedDescription
        }
    }
}

private struct MergeAllConfirmation: Equatable, Identifiable {
    let id = UUID()
    var sessions: [MergeQueue.Eligible]
    var target: String
    let defaultAutoResolve: Bool
}

/// Renders `Merge all N` (or `Merge into main` for one), the confirm sheet, and active queue rows.
struct ProjectMergeSections: View {
    @ObservedObject var model: ProjectMergeModel
    let isConnected: Bool
    let isScanning: Bool
    var haltedLostLines: Int = 0
    var onCancelItem: ((MergeQueue.Item) async -> Void)?

    @State private var pendingConfirmation: MergeAllConfirmation?

    var body: some View {
        let hasQueue = model.snapshot?.mergeQueue != nil
        if hasQueue || model.mergeProblem != nil {
            VStack(alignment: .leading, spacing: 0) {
                if hasQueue && !model.eligible.isEmpty && model.queueItems.isEmpty {
                    Button(Copy.MergeQueue.mergeAll(model.eligible.count, branch: model.targetBranch)) {
                        model.mergeProblem = nil
                        pendingConfirmation = MergeAllConfirmation(
                            sessions: model.eligible,
                            target: model.targetBranch,
                            defaultAutoResolve: model.snapshot?.mergeQueue?.autoResolve ?? true
                        )
                    }
                    .mainButton(isFilled: true)
                    .disabled(!isConnected || isScanning || model.isStartingBatch)
                    .padding(.top, 16)
                }

                if hasQueue && haltedLostLines > 0 {
                    WorkProblem(text: Copy.MergeQueue.haltedLost(haltedLostLines, branch: model.targetBranch))
                        .padding(.top, 12)
                }

                if let problem = model.mergeProblem {
                    WorkProblem(text: problem)
                        .padding(.top, 12)
                }

                if hasQueue && !model.queueItems.isEmpty {
                    queueSection
                        .padding(.top, 24)
                }
            }
            .sheet(item: $pendingConfirmation) { confirmation in
                MergeAllConfirmSheet(
                    eligible: confirmation.sessions,
                    target: confirmation.target,
                    defaultAutoResolve: confirmation.defaultAutoResolve,
                    isStarting: model.isStartingBatch,
                    problem: model.mergeProblem
                ) { autoResolve in
                    switch await model.startMergeAll(
                        sessions: confirmation.sessions,
                        target: confirmation.target,
                        autoResolve: autoResolve
                    ) {
                    case .started:
                        pendingConfirmation = nil
                    case let .refused(refreshed):
                        if refreshed.isEmpty {
                            pendingConfirmation = nil
                        } else {
                            pendingConfirmation?.sessions = refreshed
                            pendingConfirmation?.target = model.targetBranch
                        }
                    case .failed:
                        break
                    }
                }
            }
        }
    }

    private var queueSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                SectionLabel(Copy.MergeQueue.heading)
                if let batchID = model.batchID, !batchID.isEmpty {
                    Button(model.isCancellingBatch ? Copy.MergeQueue.cancelling : Copy.MergeQueue.cancel) {
                        Task { await model.cancelBatch() }
                    }
                    .plainButton()
                    .disabled(!isConnected || model.isCancellingBatch)
                    .fixedSize()
                }
            }
            .padding(.bottom, 6)

            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(model.queueItems.enumerated()), id: \.element.id) { index, item in
                    queueRow(item, hasRule: index > 0)
                }
            }
            Rule()
        }
    }

    private func queueRow(_ item: MergeQueue.Item, hasRule: Bool) -> some View {
        let title = item.title.cut(to: 60)
        var notes: [String] = []
        if !item.line.isEmpty { notes.append(item.line) }
        if let parent = item.parentBranch, !parent.isEmpty {
            notes.append(Copy.MergeQueue.stackedOn(parent))
        }
        if item.resolveRound > 0 {
            notes.append(Copy.MergeQueue.resolvingClash(round: item.resolveRound, of: 2))
        }

        return HStack(alignment: .center, spacing: 12) {
            WorkLine(
                mark: item.isWaiting ? .done : .working,
                title: title,
                note: notes.isEmpty ? nil : notes.joined(separator: ", "),
                hasRule: false
            )
            if let onCancelItem, !item.isFinishing {
                Button(Copy.MergeQueue.cancel) {
                    Task { await onCancelItem(item) }
                }
                .plainButton()
                .disabled(!isConnected)
                .fixedSize()
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}

/// Confirm sheet listing up to 8 eligible sessions plus overflow count and auto-resolve toggle.
struct MergeAllConfirmSheet: View {
    let eligible: [MergeQueue.Eligible]
    let target: String
    let defaultAutoResolve: Bool
    let isStarting: Bool
    var problem: String?
    let onConfirm: (Bool) async -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var autoResolve: Bool

    init(
        eligible: [MergeQueue.Eligible],
        target: String,
        defaultAutoResolve: Bool = true,
        isStarting: Bool = false,
        problem: String? = nil,
        onConfirm: @escaping (Bool) async -> Void
    ) {
        self.eligible = eligible
        self.target = target
        self.defaultAutoResolve = defaultAutoResolve
        self.isStarting = isStarting
        self.problem = problem
        self.onConfirm = onConfirm
        _autoResolve = State(initialValue: defaultAutoResolve)
    }

    var body: some View {
        let preview = MergeQueue.previewTitles(for: eligible, limit: 8)
        BottomSheet(title: Copy.MergeQueue.confirmTitle(eligible.count, branch: target)) {
            SheetText(Copy.MergeQueue.confirmNote(branch: target))
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(preview.shown.enumerated()), id: \.offset) { _, title in
                    Text(verbatim: title.cut(to: 60))
                        .type(.small)
                        .foregroundStyle(HG.ink)
                }
                if preview.moreCount > 0 {
                    Text(CountWords.more(preview.moreCount))
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .padding(.top, 2)
                }
            }
            .padding(.top, 14)

            Toggle(isOn: $autoResolve) {
                RowText(title: Copy.MergeQueue.autoResolve, note: Copy.MergeQueue.autoResolveNote)
            }
            .toggleStyle(SwitchStyle())
            .padding(.top, 18)
            .overlay(alignment: .top) { Rule().padding(.top, 10) }

            if let problem, !problem.isEmpty {
                WorkProblem(text: problem)
                    .padding(.top, 14)
            }

            VStack(spacing: 12) {
                Button(isStarting ? Copy.Project.merging : Copy.MergeQueue.confirmButton(eligible.count)) {
                    Task { await onConfirm(autoResolve) }
                }
                .buttonStyle(.pill())
                .disabled(isStarting || eligible.isEmpty)
                Button(Copy.Git.notNow) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isStarting)
            }
            .padding(.top, 20)
        }
    }
}

/// Shows a landed copy's Trash countdown and quiet `Remove copy` action.
struct ProjectTrashRow: View {
    let title: String
    let autoTrashAt: String?
    var isTrashed = false
    var branch = "main"
    var isRemoving = false
    var isDisabled = false
    var hasRule = false
    let onRemove: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    private var note: String? {
        if isTrashed { return Copy.MergeQueue.trashedAfterDay(branch: branch) }
        return MergeQueue.trashCountdownHours(autoTrashAt: autoTrashAt).map(Copy.MergeQueue.trashIn(hours:))
    }

    var body: some View {
        let removeButton = Button(isRemoving ? Copy.Project.removing : Copy.Project.removeCopy, action: onRemove)
            .plainButton()
            .disabled(isRemoving || isDisabled)
            .fixedSize()
        Group {
            if isTrashed {
                WorkLine(mark: .arrived, title: title, note: note, hasRule: hasRule)
            } else if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    WorkLine(mark: .arrived, title: title, note: note, hasRule: false)
                    removeButton
                }
                .overlay(alignment: .top) { if hasRule { Rule() } }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    WorkLine(mark: .arrived, title: title, note: note, hasRule: false)
                    removeButton
                }
                .overlay(alignment: .top) { if hasRule { Rule() } }
            }
        }
    }
}

/// Project merge rules on iPhone: `fetch_before_merge` editable, Mac-only settings read-only.
struct ProjectMergeRulesSection: View {
    @ObservedObject var model: ProjectMergeModel
    let isConnected: Bool

    var body: some View {
        if model.hasAnyRules, let snapshot = model.snapshot {
            let branch = model.targetBranch
            let showsFetch = snapshot.fetchBeforeMerge != nil
            let showsAutoTrash = snapshot.hasAutoTrashSetting
            let showsStrip = snapshot.stripAgentNames != nil
            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.Project.preferences)
                    .padding(.bottom, 6)

                if let fetchBeforeMerge = snapshot.fetchBeforeMerge {
                    Toggle(isOn: Binding(
                        get: { fetchBeforeMerge },
                        set: { enabled in Task { await model.setFetchBeforeMerge(enabled) } }
                    )) {
                        RowText(
                            title: Copy.MergeQueue.fetchRule(branch: branch),
                            note: fetchBeforeMerge ? Copy.MergeQueue.fetchRuleOn : Copy.MergeQueue.fetchRuleOff
                        )
                    }
                    .toggleStyle(SwitchStyle())
                    .disabled(!isConnected || model.isSavingRules)
                    .padding(.vertical, 8)
                }

                if snapshot.hasAutoTrashSetting {
                    let value = snapshot.autoTrashHours.map(Copy.MergeQueue.autoTrashHours) ?? Copy.MergeQueue.autoTrashOff
                    readOnlyRow(
                        title: Copy.MergeQueue.autoTrashRule,
                        value: value,
                        note: Copy.MergeQueue.changeOnMac,
                        hasRule: showsFetch
                    )
                }

                if let stripNames = snapshot.stripAgentNames {
                    readOnlyRow(
                        title: Copy.MergeQueue.stripNamesRule,
                        value: stripNames ? Copy.MergeQueue.ruleOn : Copy.MergeQueue.ruleOff,
                        note: Copy.MergeQueue.changeOnMac,
                        hasRule: showsFetch || showsAutoTrash
                    )
                }

                if let host = snapshot.host {
                    let value = host.signedIn ? (host.account ?? host.kind?.displayName ?? Copy.MergeQueue.ruleOn) : Copy.MergeQueue.ruleOff
                    readOnlyRow(
                        title: Copy.MergeQueue.hostAccountRule,
                        value: value,
                        note: hostNote(for: host),
                        hasRule: showsFetch || showsAutoTrash || showsStrip
                    )
                }
                Rule()
                if let problem = model.rulesProblem {
                    WorkProblem(text: problem)
                        .padding(.top, 8)
                }
            }
        }
    }

    private func hostNote(for host: ProjectHost) -> String {
        guard !host.signedIn, let kind = host.kind else {
            return Copy.MergeQueue.changeOnMac
        }
        let command = "\(host.cli ?? kind.defaultCLI) auth login"
        return "\(Copy.PullRequest.notSignedIn(host: kind.displayName, command: command)) \(Copy.MergeQueue.changeOnMac)"
    }

    private func readOnlyRow(title: String, value: String, note: String, hasRule: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                    .type(.row)
                    .foregroundStyle(HG.ink)
                if !note.isEmpty {
                    Text.marked(note, code: Sized.mono, HG.muted)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
            }
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            Text(value)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .fixedSize()
        }
        .padding(.vertical, 10)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .accessibilityElement(children: .combine)
    }
}
