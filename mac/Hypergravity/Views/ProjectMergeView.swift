import Foundation
import SwiftUI

/// Feature flags discovered from `GET /api/project` and Step 4 routes on older helpers.
struct ProjectMergeCapabilities: Equatable, Sendable {
    var mergeQueue = false
    var requests = true
    var issues = true
    var autoTrash = false
    var stripAgentNames = false
    var fetchBeforeMerge = false
    var host = false
    var publish = false

    var hasRules: Bool { autoTrash || stripAgentNames || fetchBeforeMerge || host }
    var hasAnySection: Bool { mergeQueue || requests || issues || hasRules }
}

/// Pure rules for `ProjectMergeView` so state and wording can be tested without windows.
enum ProjectMergePolicy {
    struct AutoTrashOption: Equatable, Identifiable, Sendable {
        let hours: Int?
        let title: String
        let update: ProjectMergeRulesChange.AutoTrashUpdate

        var id: String { hours.map(String.init) ?? "never" }
    }

    static var standardAutoTrashOptions: [AutoTrashOption] { [
        AutoTrashOption(hours: nil, title: Copy.MergeQueue.autoTrashNever, update: .disable),
        AutoTrashOption(hours: 24, title: Copy.MergeQueue.autoTrashDay, update: .hours(24)),
        AutoTrashOption(hours: 168, title: Copy.MergeQueue.autoTrashWeek, update: .hours(168)),
    ] }

    static func autoTrashOptions(currentHours: Int?) -> [AutoTrashOption] {
        guard let currentHours, currentHours >= 1,
              !standardAutoTrashOptions.contains(where: { $0.hours == currentHours }) else {
            return standardAutoTrashOptions
        }
        let custom = AutoTrashOption(
            hours: currentHours,
            title: Copy.MergeQueue.autoTrashHours(currentHours),
            update: .hours(currentHours)
        )
        return (standardAutoTrashOptions + [custom]).sorted { lhs, rhs in
            switch (lhs.hours, rhs.hours) {
            case (nil, nil): return false
            case (nil, _): return true
            case (_, nil): return false
            case let (a?, b?): return a < b
            }
        }
    }

    static func mergeButtonTitle(
        eligibleCount: Int,
        branch: String,
        hasQueue: Bool
    ) -> String? {
        guard hasQueue, eligibleCount > 0 else { return nil }
        return Copy.MergeQueue.mergeAll(eligibleCount, branch: branch)
    }

    static func readyOutsideQueue(
        eligible: [MergeQueue.Eligible],
        items: [MergeQueue.Item]
    ) -> [MergeQueue.Eligible] {
        let queued = Set(items.map(\.sessionID))
        return eligible.filter { !queued.contains($0.sessionID) }
    }

    static func stackParentLabel(
        parentBranch: String?,
        eligible: [MergeQueue.Eligible],
        items: [MergeQueue.Item],
        sessions: [SessionSummary]
    ) -> String? {
        guard let raw = parentBranch?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        if let match = sessions.first(where: { $0.branch == raw }) {
            return Copy.MergeQueue.stackedOn(match.title.cut(to: 40))
        }
        if let match = items.first(where: { $0.sessionID == raw }) {
            return Copy.MergeQueue.stackedOn(match.title.cut(to: 40))
        }
        if let match = eligible.first(where: { $0.sessionID == raw }) {
            return Copy.MergeQueue.stackedOn(match.title.cut(to: 40))
        }
        return Copy.MergeQueue.stackedOn(raw)
    }

    static func queueLine(for item: MergeQueue.Item, in allItems: [MergeQueue.Item]) -> String {
        let trimmed = item.line.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        if item.resolveRound > 0 {
            return Copy.MergeQueue.resolvingClash(round: item.resolveRound, of: 2)
        }
        if item.isWaiting, let blocker = allItems.first(where: { $0.place == max(1, item.place - 1) && $0.sessionID != item.sessionID }) {
            return Copy.MergeQueue.waitingFor(blocker.title.cut(to: 40))
        }
        return item.step
    }

    static func queueMark(for item: MergeQueue.Item) -> StatusMark.Kind {
        if item.resolveRound > 0 { return .waiting }
        return item.isWaiting ? .ready : .working
    }

    static func trashCountdownText(autoTrashAt: String?, now: Date = Date()) -> String? {
        guard let hours = MergeQueue.trashCountdownHours(autoTrashAt: autoTrashAt, now: now) else {
            return nil
        }
        return Copy.MergeQueue.trashIn(hours: hours)
    }

    static func hostNotSignedInNote(_ host: ProjectHost?) -> String? {
        guard let host, !host.signedIn, let kind = host.kind else { return nil }
        let cli = host.cli.flatMap { $0.isEmpty ? nil : $0 } ?? kind.defaultCLI
        return Copy.PullRequest.notSignedIn(host: kind.displayName, command: "\(cli) auth login")
    }

    static func shouldShowMergeRules(snapshot: ProjectMergeSnapshot?) -> Bool {
        guard let snapshot else { return false }
        return snapshot.hasAutoTrashSetting
            || snapshot.stripAgentNames != nil
            || snapshot.fetchBeforeMerge != nil
            || snapshot.host != nil
    }

    static func shouldShowMergeSection(snapshot: ProjectMergeSnapshot?) -> Bool {
        snapshot?.mergeQueue != nil
    }

    static func canMutate(isReadOnly: Bool, hasSnapshot: Bool, isBusy: Bool) -> Bool {
        !isReadOnly && hasSnapshot && !isBusy
    }

    static func canStartIssue(isReadOnly: Bool, hasHandler: Bool) -> Bool {
        !isReadOnly && hasHandler
    }

    static func isMissingEndpointError(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        return apiError.isMissingRoute || apiError.statusCode == 405
    }

    static func visibleConfirmTitles(from eligible: [MergeQueue.Eligible]) -> (shown: [String], moreCount: Int) {
        MergeQueue.previewTitles(for: eligible, limit: 8)
    }

    static func issueStartPrompt(for issue: ProjectIssue) -> String {
        Copy.MergeQueue.issuePrompt(number: issue.number, title: issue.title)
    }

    struct RefusalReasonRow: Equatable, Identifiable, Sendable {
        let sessionID: String
        let label: String
        let reason: String

        var id: String { sessionID }
    }

    static func unshownRefusalReasons(
        _ reasons: [String: String],
        ready: [MergeQueue.Eligible],
        items: [MergeQueue.Item],
        sessions: [SessionSummary],
        submittedTitles: [String: String] = [:]
    ) -> [RefusalReasonRow] {
        let shownIDs = Set(ready.map(\.sessionID))
        return reasons.keys.sorted().compactMap { id in
            guard !shownIDs.contains(id) else { return nil }
            let reason = (reasons[id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !reason.isEmpty else { return nil }
            let title = sessions.first(where: { $0.id == id })?.title
                ?? items.first(where: { $0.sessionID == id })?.title
                ?? submittedTitles[id]
            let label = (title?.isEmpty == false ? title! : id).cut(to: 60)
            return RefusalReasonRow(sessionID: id, label: label, reason: reason)
        }
    }
}

/// View-independent state for batch merging, pull requests, issues, and Mac-only project rules.
@MainActor
final class ProjectMergeModel: ObservableObject {
    typealias CancelItemCall = @Sendable (String) async throws -> Work?

    enum MergeAllOutcome: Equatable, Sendable {
        case started
        case refused
        case failed
    }

    @Published private(set) var snapshot: ProjectMergeSnapshot?
    @Published private(set) var capabilities = ProjectMergeCapabilities()
    @Published private(set) var isLoading = false
    @Published private(set) var isSubmittingMerge = false
    @Published private(set) var isCancellingBatch = false
    @Published private(set) var cancellingItemIDs: Set<String> = []
    @Published private(set) var isSavingRules = false
    @Published private(set) var isPublishing = false
    @Published private(set) var isOpeningRequest = false

    @Published var requestView: RequestView = .open
    @Published private(set) var failedRequestView: RequestView?
    @Published private(set) var failedOpenRequest: PullRequestSummary?
    @Published private(set) var requests: [PullRequestSummary] = []
    @Published private(set) var requestsPage = 1
    @Published private(set) var requestsHasMore = false
    @Published private(set) var isLoadingRequests = false
    @Published var requestsProblem: String?

    @Published var issueQuery = ""
    @Published private(set) var loadedIssueQuery = ""
    @Published private(set) var failedIssueQuery: String?
    @Published private(set) var issues: [ProjectIssue] = []
    @Published private(set) var issuesPage = 1
    @Published private(set) var issuesHasMore = false
    @Published private(set) var isLoadingIssues = false
    @Published var issuesProblem: String?

    @Published var problem: String?
    @Published private(set) var refusalReasons: [String: String] = [:]
    @Published private(set) var lastSubmittedTitles: [String: String] = [:]
    @Published private(set) var haltedLostLines: Int?
    @Published private(set) var publishResult: PublishProjectResponse?

    let path: String
    private let client: (any MergeQueueHelper & PullRequestHelper)?
    private let cancelSingleItem: CancelItemCall?

    private var latestPieces: [ProjectPiece] = []
    private var snapshotClock: UInt64 = 0
    private var requestsClock: UInt64 = 0
    private var issuesClock: UInt64 = 0

    init(
        path: String,
        client: (any MergeQueueHelper & PullRequestHelper)?,
        cancelSingleItem: CancelItemCall? = nil
    ) {
        self.path = path
        self.client = client
        self.cancelSingleItem = cancelSingleItem
    }

    var targetBranch: String { snapshot?.target ?? "main" }
    var mergeQueue: MergeQueue? { snapshot?.mergeQueue }
    var eligible: [MergeQueue.Eligible] { mergeQueue?.eligible ?? [] }
    var queueItems: [MergeQueue.Item] { mergeQueue?.items ?? [] }
    var hasActiveBatch: Bool { !(mergeQueue?.batchID ?? "").isEmpty || !queueItems.isEmpty }

    func load() async {
        guard let client else { return }
        await refreshSnapshot(using: client)
        guard snapshot != nil else { return }
        await withTaskGroup(of: Void.self) { group in
            if capabilities.requests {
                group.addTask { [weak self] in
                    await self?.loadRequests(view: nil, page: 1, append: false)
                }
            }
            if capabilities.issues {
                group.addTask { [weak self] in
                    await self?.loadIssues(query: nil, page: 1, append: false)
                }
            }
        }
    }

    func refreshSnapshot() async {
        guard let client else { return }
        await refreshSnapshot(using: client)
    }

    private func refreshSnapshot(using client: any MergeQueueHelper, clearsRefusalReasons: Bool = true) async {
        snapshotClock &+= 1
        let started = snapshotClock
        if snapshot == nil { isLoading = true }
        defer {
            if snapshotClock == started { isLoading = false }
        }
        do {
            let fresh = try await client.fetchProjectMerge(path: path)
            guard snapshotClock == started else { return }
            applySnapshot(fresh)
            if clearsRefusalReasons {
                refusalReasons = [:]
                lastSubmittedTitles = [:]
            }
            problem = nil
        } catch {
            guard snapshotClock == started, !error.isCancellation else { return }
            if ProjectMergePolicy.isMissingEndpointError(error) {
                capabilities.mergeQueue = false
                capabilities.autoTrash = false
                capabilities.stripAgentNames = false
                capabilities.fetchBeforeMerge = false
                capabilities.host = false
                capabilities.publish = false
                snapshot = nil
                problem = nil
            } else {
                problem = error.localizedDescription
            }
        }
    }

    private func applySnapshot(_ fresh: ProjectMergeSnapshot) {
        snapshot = fresh
        capabilities.mergeQueue = fresh.mergeQueue != nil
        capabilities.autoTrash = fresh.hasAutoTrashSetting
        capabilities.stripAgentNames = fresh.stripAgentNames != nil
        capabilities.fetchBeforeMerge = fresh.fetchBeforeMerge != nil
        capabilities.host = fresh.host != nil
        capabilities.publish = fresh.host?.signedIn == true
        reconcileLostLines()
    }

    func dismissProblem() {
        problem = nil
        refusalReasons = [:]
        lastSubmittedTitles = [:]
    }

    func loadRequests(view: RequestView? = nil, page: Int = 1, append: Bool = false) async {
        guard let client, capabilities.requests else { return }
        let chosenView = view ?? requestView
        let isViewChange = chosenView != requestView
        requestsClock &+= 1
        let started = requestsClock
        isLoadingRequests = true
        defer {
            if requestsClock == started { isLoadingRequests = false }
        }
        do {
            let reply = try await client.fetchProjectRequests(path: path, view: chosenView, page: max(1, page))
            guard requestsClock == started else { return }
            if append && !isViewChange {
                var seen = Set(requests.map(\.number))
                for item in reply.requests where seen.insert(item.number).inserted {
                    requests.append(item)
                }
            } else {
                requests = reply.requests
            }
            requestView = chosenView
            failedRequestView = nil
            failedOpenRequest = nil
            requestsPage = reply.page
            requestsHasMore = reply.hasMore
            requestsProblem = nil
        } catch {
            guard requestsClock == started, !error.isCancellation else { return }
            if ProjectMergePolicy.isMissingEndpointError(error) {
                capabilities.requests = false
                requests = []
                requestsHasMore = false
                failedRequestView = nil
                failedOpenRequest = nil
                requestsProblem = nil
            } else {
                failedRequestView = chosenView
                failedOpenRequest = nil
                requestsProblem = error.localizedDescription
            }
        }
    }

    func dismissRequestsProblem() {
        requestsProblem = nil
        failedRequestView = nil
        failedOpenRequest = nil
    }

    func loadIssues(query: String? = nil, page: Int = 1, append: Bool = false) async {
        guard let client, capabilities.issues else { return }
        let chosenQuery = (query ?? issueQuery).trimmingCharacters(in: .whitespacesAndNewlines)
        issuesClock &+= 1
        let started = issuesClock
        isLoadingIssues = true
        defer {
            if issuesClock == started { isLoadingIssues = false }
        }
        do {
            let reply = try await client.fetchProjectIssues(path: path, query: chosenQuery, state: "open", page: max(1, page))
            guard issuesClock == started else { return }
            if append && chosenQuery == loadedIssueQuery {
                var seen = Set(issues.map(\.number))
                for item in reply.issues where seen.insert(item.number).inserted {
                    issues.append(item)
                }
            } else {
                issues = reply.issues
            }
            loadedIssueQuery = chosenQuery
            failedIssueQuery = nil
            issuesPage = reply.page
            issuesHasMore = reply.hasMore
            issuesProblem = nil
        } catch {
            guard issuesClock == started, !error.isCancellation else { return }
            if ProjectMergePolicy.isMissingEndpointError(error) {
                capabilities.issues = false
                issues = []
                issuesHasMore = false
                failedIssueQuery = nil
                issuesProblem = nil
            } else {
                failedIssueQuery = chosenQuery
                issuesProblem = error.localizedDescription
            }
        }
    }

    func dismissIssuesProblem() {
        issuesProblem = nil
        failedIssueQuery = nil
    }

    @discardableResult
    func startMergeAll(
        target: String,
        sessions: [MergeQueue.Eligible],
        autoResolve: Bool
    ) async -> MergeAllOutcome {
        guard let client, !isSubmittingMerge, !sessions.isEmpty else { return .failed }
        isSubmittingMerge = true
        defer { isSubmittingMerge = false }
        refusalReasons = [:]
        lastSubmittedTitles = Dictionary(sessions.map { ($0.sessionID, $0.title) }, uniquingKeysWith: { first, _ in first })
        haltedLostLines = nil
        problem = nil
        let request = MergeAllRequest(
            path: path,
            target: target,
            sessions: sessions.map(MergeAllRequest.SessionRef.init),
            autoResolve: autoResolve
        )
        do {
            _ = try await client.startMergeAll(request)
            problem = nil
            await refreshSnapshot(using: client)
            return .started
        } catch let MergeAllError.refused(refusal) {
            let savedReasons = refusal.reasons
            // MergeAllRefusal decodes a missing `eligible` key as [], so refresh instead of wiping eligible.
            if refusal.eligible.isEmpty {
                await refreshSnapshot(using: client, clearsRefusalReasons: false)
            } else if var current = snapshot, var queue = current.mergeQueue {
                queue.eligible = refusal.eligible
                current.mergeQueue = queue
                snapshot = current
                reconcileLostLines()
            }
            refusalReasons = savedReasons
            problem = refusal.detail.isEmpty ? Copy.Row.changedMeanwhile : refusal.detail
            return .refused
        } catch {
            if !error.isCancellation {
                problem = error.localizedDescription
            }
            reconcileLostLines()
            return .failed
        }
    }

    @discardableResult
    func cancelBatch() async -> Bool {
        guard let client, !isCancellingBatch, let batchID = mergeQueue?.batchID, !batchID.isEmpty else {
            return false
        }
        isCancellingBatch = true
        defer { isCancellingBatch = false }
        do {
            _ = try await client.cancelMergeAll(path: path, batchID: batchID)
            problem = nil
            await refreshSnapshot(using: client)
            return true
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
            return false
        }
    }

    @discardableResult
    func cancelItem(sessionID: String) async -> Bool {
        guard let cancelSingleItem, !cancellingItemIDs.contains(sessionID) else { return false }
        cancellingItemIDs.insert(sessionID)
        defer { cancellingItemIDs.remove(sessionID) }
        do {
            _ = try await cancelSingleItem(sessionID)
            problem = nil
            await refreshSnapshot()
            return true
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
            return false
        }
    }

    @discardableResult
    func updateRules(_ change: ProjectMergeRulesChange) async -> Bool {
        guard let client, !isSavingRules else { return false }
        do {
            try change.validate()
        } catch {
            problem = error.localizedDescription
            return false
        }
        isSavingRules = true
        defer { isSavingRules = false }
        do {
            let updated = try await client.changeProjectMergeRules(change, path: path)
            snapshotClock &+= 1
            applySnapshot(updated)
            problem = nil
            return true
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
            return false
        }
    }

    func openRequestSession(
        number: Int,
        ownCopy: Bool = true,
        request: PullRequestSummary? = nil
    ) async -> OpenRequestResponse? {
        guard let client, !isOpeningRequest else { return nil }
        isOpeningRequest = true
        defer { isOpeningRequest = false }
        do {
            let response = try await client.openPullRequestSession(path: path, number: number, ownCopy: ownCopy)
            requestsProblem = nil
            failedOpenRequest = nil
            return response
        } catch {
            if !error.isCancellation {
                failedRequestView = nil
                failedOpenRequest = request
                requestsProblem = error.localizedDescription
            }
            return nil
        }
    }

    @discardableResult
    func publishProject(
        name: String,
        visibility: PublishProjectRequest.Visibility,
        hostAccount: String?
    ) async -> PublishProjectResponse? {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client, !isPublishing, !trimmed.isEmpty else { return nil }
        isPublishing = true
        defer { isPublishing = false }
        do {
            let result = try await client.publishProject(
                PublishProjectRequest(path: path, name: trimmed, visibility: visibility, hostAccount: hostAccount)
            )
            publishResult = result
            problem = nil
            await refreshSnapshot(using: client)
            return result
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
            return nil
        }
    }

    func syncLostLines(from pieces: [ProjectPiece]) {
        latestPieces = pieces
        reconcileLostLines()
    }

    private func reconcileLostLines() {
        guard hasActiveBatch else {
            haltedLostLines = nil
            return
        }
        haltedLostLines = latestPieces.first(where: { $0.stage == .lost }).map { max(1, $0.lostLines) }
    }
}

/// Mac merge queue, pull requests, issues, auto-trash countdowns, and Mac-only project rules.
/// Mount inside `ProjectView` with `.id(path)` and coordinate `isQuiet` with `ProjectPageView`.
struct ProjectMergeView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window: WindowModel?
    @Environment(\.dynamicTypeSize) private var typeSize

    let path: String
    var projectPicture: ProjectPicture? = nil
    var isQuiet = false
    var isReadOnly = false
    var isLooking = false
    var onOpenSession: ((String) -> Void)? = nil
    var onStartIssue: ((ProjectIssue) -> Void)? = nil
    var onRemoveCopy: ((String) -> Void)? = nil
    var onOpenURL: ((URL) -> Void)? = nil

    @StateObject private var model: ProjectMergeModel
    @State private var confirmingBatch: (sessions: [MergeQueue.Eligible], target: String)?
    @State private var autoResolveDraft = true
    @State private var showsPublishSheet = false
    @State private var lastSearchedQuery = ""

    init(
        path: String,
        client: APIClient?,
        projectPicture: ProjectPicture? = nil,
        isQuiet: Bool = false,
        isReadOnly: Bool = false,
        isLooking: Bool = false,
        onOpenSession: ((String) -> Void)? = nil,
        onStartIssue: ((ProjectIssue) -> Void)? = nil,
        onRemoveCopy: ((String) -> Void)? = nil,
        onOpenURL: ((URL) -> Void)? = nil
    ) {
        self.path = path
        self.projectPicture = projectPicture
        self.isQuiet = isQuiet
        self.isReadOnly = isReadOnly
        self.isLooking = isLooking
        self.onOpenSession = onOpenSession
        self.onStartIssue = onStartIssue
        self.onRemoveCopy = onRemoveCopy
        self.onOpenURL = onOpenURL
        let cancelItem: ProjectMergeModel.CancelItemCall?
        if let apiClient = client {
            cancelItem = { @Sendable sessionID in
                try await apiClient.cancelProjectLanding(sessionID: sessionID)
            }
        } else {
            cancelItem = nil
        }
        _model = StateObject(wrappedValue: ProjectMergeModel(path: path, client: client, cancelSingleItem: cancelItem))
    }

    private var effectiveReadOnly: Bool { isReadOnly || !app.isConnected }
    private var hasSnapshot: Bool { model.snapshot != nil }
    private var branch: String { model.targetBranch }

    var body: some View {
        // A stack, not a group: a group with nothing in it never runs the task that would fill it.
        VStack(spacing: 0) {
            if let snapshot = model.snapshot, model.capabilities.hasAnySection {
                sections(snapshot)
            } else if model.isLoading {
                HStack(spacing: 10) {
                    TurningArc(size: 14, lineWidth: 1.5)
                    Text(Copy.Project.scanning).type(.macRow).foregroundStyle(HG.muted)
                }
                .padding(.vertical, 12)
            } else if let problem = model.problem {
                VStack(alignment: .leading, spacing: 8) {
                    WorkProblem(text: problem)
                    Button(Copy.Files.tryAgain) { Task { await model.load() } }
                        .buttonStyle(.macQuiet(HG.accentText))
                }
                .padding(.vertical, 12)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .task(id: effectiveReadOnly) {
            guard !effectiveReadOnly else { return }
            model.syncLostLines(from: projectPicture?.pieces ?? [])
            await model.load()
        }
        .task(id: !effectiveReadOnly && !model.queueItems.isEmpty) {
            while !effectiveReadOnly && !model.queueItems.isEmpty && !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
                await model.refreshSnapshot()
            }
        }
        .onChange(of: projectPicture?.pieces ?? [], initial: true) { _, pieces in
            model.syncLostLines(from: pieces)
        }
        .sheet(isPresented: Binding(
            get: { confirmingBatch != nil },
            set: { if !$0 { confirmingBatch = nil } }
        )) {
            if let batch = confirmingBatch {
                MergeAllConfirmSheet(
                    sessions: batch.sessions,
                    branch: batch.target,
                    autoResolve: $autoResolveDraft,
                    isSubmitting: model.isSubmittingMerge,
                    problem: model.problem
                ) {
                    Task {
                        guard !effectiveReadOnly else { return }
                        let outcome = await model.startMergeAll(target: batch.target, sessions: batch.sessions, autoResolve: autoResolveDraft)
                        if outcome == .started || outcome == .refused {
                            confirmingBatch = nil
                        }
                    }
                }
            }
        }
        .sheet(isPresented: $showsPublishSheet) {
            PublishProjectSheet(
                defaultName: PathWords.name(path),
                accounts: model.snapshot?.host?.accounts ?? [],
                defaultAccount: model.snapshot?.host?.account,
                isPublishing: model.isPublishing,
                problem: model.problem
            ) { name, visibility, account in
                Task {
                    if await model.publishProject(name: name, visibility: visibility, hostAccount: account) != nil {
                        showsPublishSheet = false
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func sections(_ snapshot: ProjectMergeSnapshot) -> some View {
        let readyOutside = snapshot.mergeQueue.map {
            ProjectMergePolicy.readyOutsideQueue(eligible: $0.eligible, items: $0.items)
        } ?? []
        let extraReasons = ProjectMergePolicy.unshownRefusalReasons(
            model.refusalReasons,
            ready: readyOutside,
            items: snapshot.mergeQueue?.items ?? [],
            sessions: app.sessions,
            submittedTitles: model.lastSubmittedTitles
        )
        VStack(alignment: .leading, spacing: 24) {
            if let problem = model.problem {
                VStack(alignment: .leading, spacing: 4) {
                    ProblemLine(text: problem) { model.dismissProblem() }
                    ForEach(extraReasons) { entry in
                        WorkProblem(text: "\(entry.label): \(entry.reason)")
                    }
                }
            } else if !extraReasons.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(extraReasons) { entry in
                        WorkProblem(text: "\(entry.label): \(entry.reason)")
                    }
                }
            }
            if let lostLines = model.haltedLostLines {
                WorkProblem(text: Copy.MergeQueue.haltedLost(lostLines, branch: branch))
            }
            if let mergeQueue = snapshot.mergeQueue {
                mergeHeaderButton(mergeQueue)
                if !mergeQueue.items.isEmpty {
                    queueSection(mergeQueue)
                }
                if !readyOutside.isEmpty {
                    readyOutsideSection(readyOutside, items: mergeQueue.items)
                } else if mergeQueue.items.isEmpty && mergeQueue.eligible.isEmpty {
                    Text(Copy.MergeQueue.everythingIn(branch))
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                }
            }
            let trashPieces = landedTrashPieces(snapshot)
            if !trashPieces.isEmpty {
                autoTrashSection(trashPieces, trashMap: snapshot.pieceAutoTrashAt)
            }
            if model.capabilities.requests {
                requestsSection(snapshot.host)
            }
            if model.capabilities.issues {
                issuesSection
            }
            if ProjectMergePolicy.shouldShowMergeRules(snapshot: snapshot) {
                rulesSection(snapshot)
            }
        }
    }

    @ViewBuilder
    private func mergeHeaderButton(_ queue: MergeQueue) -> some View {
        if let title = ProjectMergePolicy.mergeButtonTitle(
            eligibleCount: queue.eligible.count,
            branch: branch,
            hasQueue: model.capabilities.mergeQueue
        ) {
            HStack {
                Spacer(minLength: 0)
                Button(title) {
                    model.problem = nil
                    autoResolveDraft = queue.autoResolve
                    confirmingBatch = (queue.eligible, branch)
                }
                .buttonStyle(.macPill(isFilled: !isQuiet))
                .disabled(effectiveReadOnly || isLooking || model.isSubmittingMerge)
            }
        }
    }

    private func queueSection(_ queue: MergeQueue) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline) {
                MacLabel(Copy.MergeQueue.heading)
                Spacer(minLength: 8)
                if !(queue.batchID ?? "").isEmpty {
                    Button(model.isCancellingBatch ? Copy.MergeQueue.cancelling : Copy.MergeQueue.cancel) {
                        Task { await model.cancelBatch() }
                    }
                    .buttonStyle(.macQuiet())
                    .disabled(effectiveReadOnly || model.isCancellingBatch)
                }
            }
            .padding(.bottom, 6)

            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(queue.items.enumerated()), id: \.element.id) { index, item in
                    queueRow(item, queue: queue, hasRule: index > 0)
                }
            }
            Rule()
        }
    }

    private func queueRow(_ item: MergeQueue.Item, queue: MergeQueue, hasRule: Bool) -> some View {
        let line = ProjectMergePolicy.queueLine(for: item, in: queue.items)
        let stackNote = ProjectMergePolicy.stackParentLabel(
            parentBranch: item.parentBranch,
            eligible: queue.eligible,
            items: queue.items,
            sessions: app.sessions
        )
        let isCancelling = model.cancellingItemIDs.contains(item.sessionID)
        let rowContent = HStack(alignment: .firstTextBaseline, spacing: 10) {
            StatusMark(kind: ProjectMergePolicy.queueMark(for: item), size: 13)
                .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: item.title.cut(to: 60))
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Text(verbatim: line)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if let stackNote {
                    Text(verbatim: stackNote)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    rowContent
                    Button(isCancelling ? Copy.MergeQueue.cancelling : Copy.MergeQueue.cancel) {
                        Task { await model.cancelItem(sessionID: item.sessionID) }
                    }
                    .buttonStyle(.macQuiet())
                    .disabled(effectiveReadOnly || isCancelling || item.isFinishing)
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    rowContent
                    Button(isCancelling ? Copy.MergeQueue.cancelling : Copy.MergeQueue.cancel) {
                        Task { await model.cancelItem(sessionID: item.sessionID) }
                    }
                    .buttonStyle(.macQuiet())
                    .disabled(effectiveReadOnly || isCancelling || item.isFinishing)
                    .fixedSize()
                }
            }
        }
        .padding(.vertical, 8)
        .opacity(effectiveReadOnly ? 0.6 : 1)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func readyOutsideSection(_ ready: [MergeQueue.Eligible], items: [MergeQueue.Item]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.MergeQueue.readyOutsideQueue).padding(.bottom, 6)
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(ready.enumerated()), id: \.element.id) { index, entry in
                    let stackNote = ProjectMergePolicy.stackParentLabel(
                        parentBranch: entry.parentBranch,
                        eligible: ready,
                        items: items,
                        sessions: app.sessions
                    )
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        StatusMark(kind: .ready, size: 13)
                            .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: entry.title.cut(to: 60))
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                            if let reason = model.refusalReasons[entry.sessionID], !reason.isEmpty {
                                Text(verbatim: reason)
                                    .type(.macNote)
                                    .foregroundStyle(HG.bad)
                                    .fixedSize(horizontal: false, vertical: true)
                            } else if let stackNote {
                                Text(verbatim: stackNote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.dim)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.vertical, 8)
                    .opacity(effectiveReadOnly ? 0.6 : 1)
                    .overlay(alignment: .top) { if index > 0 { Rule() } }
                }
            }
            Rule()
        }
    }

    private func landedTrashPieces(_ snapshot: ProjectMergeSnapshot) -> [ProjectPiece] {
        guard let pieces = projectPicture?.pieces else { return [] }
        return pieces.filter { $0.stage == .landed && $0.liesAround && snapshot.pieceAutoTrashAt[$0.id] != nil }
    }

    private func autoTrashSection(_ pieces: [ProjectPiece], trashMap: [String: String]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.MergeQueue.inMainTrashNote(branch)).padding(.bottom, 6)
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(pieces.enumerated()), id: \.element.id) { index, piece in
                    let countdown = ProjectMergePolicy.trashCountdownText(autoTrashAt: trashMap[piece.id])
                    HStack(alignment: .center, spacing: 12) {
                        StatusMark(kind: .arrived, size: 13)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: piece.title.cut(to: 60))
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                            if let countdown {
                                Text(countdown)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        if let sessionID = piece.session, let onRemoveCopy {
                            Button(Copy.Project.removeCopy) { onRemoveCopy(sessionID) }
                                .buttonStyle(.macQuiet())
                                .disabled(effectiveReadOnly)
                                .fixedSize()
                        }
                    }
                    .padding(.vertical, 8)
                    .opacity(effectiveReadOnly ? 0.6 : 1)
                    .overlay(alignment: .top) { if index > 0 { Rule() } }
                }
            }
            Rule()
        }
    }

    private func requestsSection(_ host: ProjectHost?) -> some View {
        let selection = Binding<RequestView>(
            get: { model.requestView },
            set: { next in
                guard next != model.requestView else { return }
                Task { await model.loadRequests(view: next, page: 1, append: false) }
            }
        )
        return VStack(alignment: .leading, spacing: 8) {
            let headerLayout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
            headerLayout {
                MacLabel(Copy.MergeQueue.pullRequestsHeading)
                Spacer(minLength: 0)
                SegmentRow(
                    label: Copy.MergeQueue.pullRequestsHeading,
                    options: RequestView.allCases,
                    selection: selection,
                    minHeight: 28
                ) { $0.title }
                .frame(maxWidth: typeSize.isAccessibilitySize ? .infinity : 280)
            }

            if let note = ProjectMergePolicy.hostNotSignedInNote(host) {
                Text.marked(note, code: .macMonoSmall, HG.muted)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let requestsProblem = model.requestsProblem {
                VStack(alignment: .leading, spacing: 4) {
                    ProblemLine(text: requestsProblem) { model.dismissRequestsProblem() }
                    Flow(spacing: 14, lineSpacing: 4) {
                        if let retryView = model.failedRequestView ?? (model.failedOpenRequest == nil ? model.requestView : nil) {
                            Button(Copy.Files.tryAgain) {
                                Task { await model.loadRequests(view: retryView, page: 1, append: false) }
                            }
                            .buttonStyle(.macQuiet(HG.accentText))
                            .disabled(effectiveReadOnly || model.isLoadingRequests)
                        }
                        if let failed = model.failedOpenRequest, let url = failed.safeURL {
                            let hostName = failed.host?.displayName ?? host?.kind?.displayName ?? Copy.Screen.labelGithub
                            Button(Copy.PullRequest.openOn(hostName)) { openURL(url) }
                                .buttonStyle(.macQuiet(HG.accentText))
                        }
                    }
                }
            }

            if model.isLoadingRequests && model.requests.isEmpty {
                HStack(spacing: 8) {
                    TurningArc(size: 12, lineWidth: 1.4)
                    Text(Copy.MergeQueue.checkingRequests).type(.macNote).foregroundStyle(HG.muted)
                }
                .padding(.vertical, 8)
            } else if model.requests.isEmpty {
                Text(Copy.PullRequest.empty)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(model.requests.enumerated()), id: \.element.id) { index, request in
                        Button {
                            openRequest(request)
                        } label: {
                            MacRowText(
                                title: Copy.Phrase.requestTitle("\(Copy.PullRequest.tab(request.number))", "\(request.title)"),
                                note: request.statusSummary,
                                noteLines: 2
                            )
                            .padding(.vertical, 8)
                        }
                        .buttonStyle(.row)
                        .disabled(effectiveReadOnly || model.isOpeningRequest)
                        .opacity(effectiveReadOnly ? 0.6 : 1)
                        .overlay(alignment: .top) { if index > 0 { Rule() } }
                    }
                    if model.requestsHasMore {
                        Button(Copy.MergeQueue.showMore) {
                            Task { await model.loadRequests(view: model.requestView, page: model.requestsPage + 1, append: true) }
                        }
                        .buttonStyle(.macQuiet())
                        .disabled(effectiveReadOnly || model.isLoadingRequests)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            }
        }
    }

    private var issuesSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            let headerLayout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
            headerLayout {
                MacLabel(Copy.Issues.heading)
                Spacer(minLength: 0)
                TextField("", text: $model.issueQuery, prompt: Text(Copy.MergeQueue.issuesSearch).foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .frame(maxWidth: typeSize.isAccessibilitySize ? .infinity : 220)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.dim, lineWidth: 1) }
                    .accessibilityLabel(Copy.MergeQueue.issuesSearch)
                    .onSubmit {
                        lastSearchedQuery = model.issueQuery
                        Task { await model.loadIssues(query: model.issueQuery, page: 1, append: false) }
                    }
                    .task(id: model.issueQuery) {
                        guard model.issueQuery != lastSearchedQuery else { return }
                        try? await Task.sleep(for: .milliseconds(300))
                        guard !Task.isCancelled else { return }
                        lastSearchedQuery = model.issueQuery
                        await model.loadIssues(query: model.issueQuery, page: 1, append: false)
                    }
            }

            if let issuesProblem = model.issuesProblem {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    ProblemLine(text: issuesProblem) { model.dismissIssuesProblem() }
                    Button(Copy.Files.tryAgain) {
                        let query = model.failedIssueQuery ?? model.issueQuery
                        lastSearchedQuery = query
                        Task { await model.loadIssues(query: query, page: 1, append: false) }
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(effectiveReadOnly || model.isLoadingIssues)
                    .fixedSize()
                }
            }

            if model.isLoadingIssues && model.issues.isEmpty {
                HStack(spacing: 8) {
                    TurningArc(size: 12, lineWidth: 1.4)
                    Text(Copy.MergeQueue.checkingIssues).type(.macNote).foregroundStyle(HG.muted)
                }
                .padding(.vertical, 8)
            } else if model.issues.isEmpty {
                Text(Copy.Issues.empty)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(model.issues.enumerated()), id: \.element.id) { index, issue in
                        issueRow(issue, hasRule: index > 0)
                    }
                    if model.issuesHasMore {
                        Button(Copy.MergeQueue.showMore) {
                            Task { await model.loadIssues(query: model.issueQuery, page: model.issuesPage + 1, append: true) }
                        }
                        .buttonStyle(.macQuiet())
                        .disabled(effectiveReadOnly || model.isLoadingIssues)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            }
        }
    }

    private func issueRow(_ issue: ProjectIssue, hasRule: Bool) -> some View {
        let labelText = issue.labels.joined(separator: ", ")
        let canStart = ProjectMergePolicy.canStartIssue(isReadOnly: effectiveReadOnly, hasHandler: onStartIssue != nil)
        let startButton = Button(Copy.Issues.startSession) {
            onStartIssue?(issue)
        }
        .buttonStyle(.macQuiet(HG.accentText))
        .disabled(!canStart)
        .fixedSize()

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    MacRowText(title: "#\(issue.number) \(issue.title)", note: labelText.isEmpty ? nil : labelText)
                    if onStartIssue != nil { startButton }
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    MacRowText(title: "#\(issue.number) \(issue.title)", note: labelText.isEmpty ? nil : labelText)
                    if onStartIssue != nil { startButton }
                }
            }
        }
        .padding(.vertical, 8)
        .opacity(effectiveReadOnly ? 0.6 : 1)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func rulesSection(_ snapshot: ProjectMergeSnapshot) -> some View {
        let rulesDisabled = !ProjectMergePolicy.canMutate(
            isReadOnly: effectiveReadOnly,
            hasSnapshot: hasSnapshot,
            isBusy: model.isSavingRules
        )
        return VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.MergeQueue.rulesHeading).padding(.bottom, 6)

            if snapshot.hasAutoTrashSetting {
                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.MergeQueue.autoTrashRule)
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                        .padding(.top, 8)
                    ForEach(Array(ProjectMergePolicy.autoTrashOptions(currentHours: snapshot.autoTrashHours).enumerated()), id: \.element.id) { index, option in
                        MacChoiceRow(
                            title: option.title,
                            isOn: snapshot.autoTrashHours == option.hours,
                            hasRule: index > 0
                        ) {
                            guard snapshot.autoTrashHours != option.hours else { return }
                            Task { await model.updateRules(ProjectMergeRulesChange(autoTrashHours: option.update)) }
                        }
                        .disabled(rulesDisabled)
                    }
                }
                .overlay(alignment: .top) { Rule() }
            }

            if let strip = snapshot.stripAgentNames {
                SwitchRow(
                    title: Copy.MergeQueue.stripNamesRule,
                    hasRule: snapshot.hasAutoTrashSetting,
                    isOn: Binding(
                        get: { strip },
                        set: { value in
                            Task { await model.updateRules(ProjectMergeRulesChange(stripAgentNames: value)) }
                        }
                    )
                )
                .disabled(rulesDisabled)
            }

            if let fetch = snapshot.fetchBeforeMerge {
                SwitchRow(
                    title: Copy.MergeQueue.fetchRule(branch: branch),
                    hasRule: true,
                    isOn: Binding(
                        get: { fetch },
                        set: { value in
                            Task { await model.updateRules(ProjectMergeRulesChange(fetchBeforeMerge: value)) }
                        }
                    )
                )
                .disabled(rulesDisabled)
            }

            if let host = snapshot.host {
                hostRulesBlock(host, disabled: rulesDisabled)
            }

            if let result = model.publishResult {
                HStack(spacing: 12) {
                    Text(Copy.MergeQueue.remoteCreated)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                    if let url = WorkSteps.safeHTTPSURL(result.url) {
                        Button(Copy.PullRequest.openOn(result.host?.displayName ?? Copy.Screen.labelGithub)) { openURL(url) }
                            .buttonStyle(.macQuiet(HG.accentText))
                    }
                }
                .padding(.vertical, 8)
                .overlay(alignment: .top) { Rule() }
            }

            HStack(spacing: 16) {
                Button(Copy.MergeQueue.revokeHooks) {
                    Task { await model.updateRules(ProjectMergeRulesChange(revokeHooks: .all)) }
                }
                .buttonStyle(.macQuiet())
                .disabled(rulesDisabled)

                if model.capabilities.publish {
                    Button(Copy.MergeQueue.publishProject) {
                        model.problem = nil
                        showsPublishSheet = true
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(effectiveReadOnly || model.isPublishing)
                }
            }
            .padding(.vertical, 6)
            .overlay(alignment: .top) { Rule() }
            Rule()
        }
    }

    @ViewBuilder
    private func hostRulesBlock(_ host: ProjectHost, disabled: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(Copy.MergeQueue.hostAccountRule)
                .type(.macRow)
                .foregroundStyle(HG.ink)
                .padding(.top, 8)
            if let note = ProjectMergePolicy.hostNotSignedInNote(host) {
                Text.marked(note, code: .macMonoSmall, HG.muted)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.bottom, 6)
            } else if host.accounts.isEmpty {
                let fallback = host.account ?? host.kind?.displayName ?? ""
                if !fallback.isEmpty {
                    Text(fallback)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .padding(.bottom, 8)
                }
            } else {
                ForEach(Array(host.accounts.enumerated()), id: \.element) { index, account in
                    MacChoiceRow(
                        title: account,
                        isOn: host.account == account,
                        hasRule: index > 0
                    ) {
                        guard host.account != account else { return }
                        Task { await model.updateRules(ProjectMergeRulesChange(hostAccount: account)) }
                    }
                    .disabled(disabled)
                }
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    private func openRequest(_ request: PullRequestSummary) {
        Task {
            guard let response = await model.openRequestSession(number: request.number, ownCopy: true, request: request),
                  let sessionID = response.sessionID else {
                return
            }
            if let summary = response.session {
                app.openedRequest(summary)
            }
            app.refresh()
            // Wait until the confirmed session list contains sessionID so an in-flight poll
            // cannot drop a cached entry and bounce MainWindow back to StartView or flash "Session deleted".
            for attempt in 0..<35 {
                if app.sessions.contains(where: { $0.id == sessionID }) { break }
                if attempt == 3 { app.refresh() }
                try? await Task.sleep(for: .milliseconds(100))
                if Task.isCancelled { return }
            }
            guard !Task.isCancelled else { return }
            if !app.sessions.contains(where: { $0.id == sessionID }),
               app.session(sessionID) == nil {
                model.requestsProblem = Copy.Screen.labelCouldnTOpenPullRequestSessionTry // words: draft
                return
            }
            if let onOpenSession {
                onOpenSession(sessionID)
            } else {
                window?.show(sessionID)
                if window?.sessionID == sessionID {
                    window?.openRequestTab()
                }
            }
        }
    }

    private func openURL(_ url: URL) {
        if let onOpenURL {
            onOpenURL(url)
        } else {
            Outside.open(url)
        }
    }
}

private struct MergeAllConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss

    let sessions: [MergeQueue.Eligible]
    let branch: String
    @Binding var autoResolve: Bool
    let isSubmitting: Bool
    let problem: String?
    let onConfirm: () -> Void

    var body: some View {
        let preview = ProjectMergePolicy.visibleConfirmTitles(from: sessions)
        VStack(alignment: .leading, spacing: 0) {
            AskText(
                title: Copy.MergeQueue.confirmTitle(sessions.count, branch: branch),
                text: Copy.MergeQueue.confirmNote(branch: branch)
            )
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(preview.shown.enumerated()), id: \.offset) { _, title in
                    Text(verbatim: title.cut(to: 60))
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                }
                if preview.moreCount > 0 {
                    Text(CountWords.more(preview.moreCount))
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                }
            }
            .padding(.top, 14)

            SwitchRow(
                title: Copy.MergeQueue.autoResolve,
                note: Copy.MergeQueue.autoResolveNote,
                hasRule: true,
                isOn: $autoResolve
            )
            .padding(.top, 14)

            if let problem, !problem.isEmpty {
                WorkProblem(text: problem)
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.MergeQueue.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(isSubmitting)
                Button(Copy.MergeQueue.confirmButton(sessions.count), action: onConfirm)
                    .buttonStyle(.macPill(isFilled: true))
                    .keyboardShortcut(.defaultAction)
                    .disabled(isSubmitting || sessions.isEmpty)
            }
            .padding(.top, 20)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

private struct PublishProjectSheet: View {
    @Environment(\.dismiss) private var dismiss

    let defaultName: String
    let accounts: [String]
    let defaultAccount: String?
    let isPublishing: Bool
    let problem: String?
    let onPublish: (String, PublishProjectRequest.Visibility, String?) -> Void

    @State private var name = ""
    @State private var visibility: PublishProjectRequest.Visibility = .private
    @State private var account = ""

    var body: some View {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        VStack(alignment: .leading, spacing: 14) {
            Text(Copy.MergeQueue.publishProject)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)

            VStack(alignment: .leading, spacing: 6) {
                MacLabel(Copy.MergeQueue.publishName)
                TextField("", text: $name)
                    .textFieldStyle(.plain)
                    .type(.macBody)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.dim, lineWidth: 1) }
                    .accessibilityLabel(Copy.MergeQueue.publishName)
            }

            SegmentRow(
                label: Copy.MergeQueue.publishProject,
                options: [PublishProjectRequest.Visibility.private, .public],
                selection: $visibility,
                minHeight: 30
            ) { value in
                value == .private ? Copy.MergeQueue.publishPrivate : Copy.MergeQueue.publishPublic
            }

            if !accounts.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    MacLabel(Copy.MergeQueue.hostAccountRule).padding(.bottom, 4)
                    ForEach(Array(accounts.enumerated()), id: \.element) { index, item in
                        MacChoiceRow(title: item, isOn: account == item, hasRule: index > 0) {
                            account = item
                        }
                    }
                }
            }

            if let problem, !problem.isEmpty {
                WorkProblem(text: problem)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.MergeQueue.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                    .disabled(isPublishing)
                Button(isPublishing ? Copy.MergeQueue.publishing : Copy.MergeQueue.publishButton) {
                    onPublish(trimmed, visibility, account.isEmpty ? nil : account)
                }
                .buttonStyle(.macPill(isFilled: true))
                .keyboardShortcut(.defaultAction)
                .disabled(isPublishing || trimmed.isEmpty)
            }
            .padding(.top, 6)
        }
        .padding(26)
        .frame(width: 420, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear {
            name = defaultName
            account = defaultAccount ?? accounts.first ?? ""
        }
    }
}
